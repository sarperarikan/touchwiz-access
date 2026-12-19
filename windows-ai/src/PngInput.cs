// Copyright (C) 2026 AccessiMind Contributors
// Covered by the GNU General Public License version 2 or later.

using System.Buffers.Binary;

namespace TouchWiz.WindowsAI;

internal static class PngInput
{
    internal const int MaxBytes = 8 * 1024 * 1024;
    private const int MaxEdge = 8192;
    private const long MaxPixels = 24_000_000;
    private const int HeaderSize = 33;

    internal static async Task<MemoryStream?> ReadAsync(Stream input)
    {
        MemoryStream? png = new();
        try
        {
            var buffer = new byte[64 * 1024];
            while (true)
            {
                int remaining = MaxBytes - (int)png.Length;
                int read = await input.ReadAsync(buffer.AsMemory(0, Math.Min(buffer.Length, remaining + 1)));
                if (read == 0)
                    break;
                if (read > remaining)
                    return null;
                png.Write(buffer, 0, read);
            }

            if (!HasSafeHeader(png.GetBuffer().AsSpan(0, (int)png.Length)))
                return null;
            png.Position = 0;
            var result = png;
            png = null;
            return result;
        }
        finally
        {
            png?.Dispose();
        }
    }

    private static bool HasSafeHeader(ReadOnlySpan<byte> data)
    {
        ReadOnlySpan<byte> signature = [137, 80, 78, 71, 13, 10, 26, 10];
        if (data.Length < HeaderSize || !data.StartsWith(signature)
            || BinaryPrimitives.ReadUInt32BigEndian(data[8..12]) != 13
            || !data[12..16].SequenceEqual("IHDR"u8))
            return false;

        uint width = BinaryPrimitives.ReadUInt32BigEndian(data[16..20]);
        uint height = BinaryPrimitives.ReadUInt32BigEndian(data[20..24]);
        return width is > 0 and <= MaxEdge && height is > 0 and <= MaxEdge
            && (long)width * height <= MaxPixels;
    }
}
