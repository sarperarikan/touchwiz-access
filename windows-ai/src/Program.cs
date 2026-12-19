// Copyright (C) 2026 AccessiMind Contributors
// Covered by the GNU General Public License version 2 or later.

using System.Runtime.InteropServices;
using System.Text;
using System.Text.Json;
using System.Text.Json.Serialization;
using Microsoft.Graphics.Imaging;
using Microsoft.Windows.AI;
using Microsoft.Windows.AI.ContentSafety;
using Microsoft.Windows.AI.Imaging;
using Windows.Graphics.Imaging;

namespace TouchWiz.WindowsAI;

internal static class Program
{
    private const int InsufficientBuffer = 122;

    [DllImport("kernel32.dll", ExactSpelling = true)]
    private static extern int GetCurrentPackageFullName(ref uint packageFullNameLength, nint packageFullName);

    private static async Task Main(string[] args)
    {
        Reply reply;
        try
        {
            reply = args switch
            {
                ["status"] => CheckPlatform() ?? WindowsDescription.Status(),
                ["prepare"] => await PrepareAsync(),
                ["describe"] => await DescribeAsync(),
                _ => new("error"),
            };
        }
        catch (Exception error) when (error is DllNotFoundException or TypeLoadException or EntryPointNotFoundException)
        {
            reply = new("unavailable");
        }
        catch (Exception)
        {
            reply = new("error");
        }

        Console.OutputEncoding = new UTF8Encoding(encoderShouldEmitUTF8Identifier: false);
        Console.WriteLine(JsonSerializer.Serialize(reply));
    }

    private static async Task<Reply> PrepareAsync()
    {
        // The launcher keeps its input pipe open until it checks our package
        // family. Preparation never starts with unconfirmed or trailing input.
        using var input = Console.OpenStandardInput();
        var unexpected = new byte[1];
        if (await input.ReadAsync(unexpected.AsMemory()) != 0)
            return new("error");
        return CheckPlatform() ?? await WindowsDescription.PrepareAsync();
    }

    private static async Task<Reply> DescribeAsync()
    {
        using var input = await PngInput.ReadAsync(Console.OpenStandardInput());
        return input is null
            ? new("invalidImage")
            : CheckPlatform() ?? await WindowsDescription.DescribeAsync(input);
    }

    private static Reply? CheckPlatform()
    {
        if (!OperatingSystem.IsWindowsVersionAtLeast(10, 0, 26100))
            return new("osUpdateNeeded");

        uint packageLength = 0;
        return GetCurrentPackageFullName(ref packageLength, 0) == InsufficientBuffer
            ? null
            : new("unavailable");
    }
}

internal sealed record Reply(
    [property: JsonPropertyName("status")] string Status,
    [property: JsonPropertyName("description"), JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingNull)]
    string? Description = null
);

internal static class WindowsDescription
{
    internal static Reply Status() => new(ToStatus(ImageDescriptionGenerator.GetReadyState()));

    internal static async Task<Reply> PrepareAsync()
    {
        var state = ImageDescriptionGenerator.GetReadyState();
        if (state != AIFeatureReadyState.NotReady)
            return new(ToStatus(state));

        // Preparation is separate from availability checks and image processing.
        var result = await ImageDescriptionGenerator.EnsureReadyAsync();
        state = ImageDescriptionGenerator.GetReadyState();
        return state == AIFeatureReadyState.NotReady && result.Status != AIFeatureReadyResultState.Success
            ? new("error")
            : new(ToStatus(state));
    }

    internal static async Task<Reply> DescribeAsync(MemoryStream input)
    {
        Mark("describe:ready-state");
        var state = ImageDescriptionGenerator.GetReadyState();
        if (state != AIFeatureReadyState.Ready)
            return new(ToStatus(state));

        SoftwareBitmap bitmap;
        try
        {
            Mark("describe:decoder-create");
            using var image = input.AsRandomAccessStream();
            var decoder = await BitmapDecoder.CreateAsync(BitmapDecoder.PngDecoderId, image);
            Mark("describe:decoder-read");
            bitmap = await decoder.GetSoftwareBitmapAsync(BitmapPixelFormat.Bgra8, BitmapAlphaMode.Premultiplied);
            Mark("describe:bitmap-decoded");
        }
        catch (COMException)
        {
            return new("invalidImage");
        }

        using (bitmap)
        {
            Mark("describe:generator-create");
            using var generator = await ImageDescriptionGenerator.CreateAsync();
            Mark("describe:image-buffer-create");
            using var frame = ImageBuffer.CreateForSoftwareBitmap(bitmap);
            Mark("describe:content-filter-create");
            var contentFilter = new ContentFilterOptions();
            Mark("describe:inference");
            var result = await generator.DescribeAsync(frame, ImageDescriptionKind.AccessibleDescription, contentFilter);
            Mark("describe:read-result");
            var description = result.Description?.Trim();
            if (string.IsNullOrEmpty(description))
                return new("error");
            if (description.Length > 8000)
            {
                int end = char.IsHighSurrogate(description[7998]) ? 7998 : 7999;
                description = description[..end].TrimEnd() + "…";
            }
            Mark("describe:disposing");
            return new("ok", description);
        }
    }

    private static void Mark(string stage)
    {
        if (Environment.GetEnvironmentVariable("TOUCHWIZ_AI_DIAGNOSTICS") == "1")
            Console.Error.WriteLine(stage);
    }

    private static string ToStatus(AIFeatureReadyState state) => state switch
    {
        AIFeatureReadyState.Ready => "ready",
        AIFeatureReadyState.NotReady => "notReady",
        AIFeatureReadyState.NotSupportedOnCurrentSystem => "unsupported",
        AIFeatureReadyState.NotCompatibleWithSystemHardware => "hardwareUnsupported",
        AIFeatureReadyState.OSUpdateNeeded => "osUpdateNeeded",
        AIFeatureReadyState.DisabledByUser => "disabled",
        AIFeatureReadyState.CapabilityMissing => "capabilityMissing",
        _ => "unavailable",
    };
}
