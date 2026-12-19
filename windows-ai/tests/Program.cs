// Copyright (C) 2026 AccessiMind Contributors
// Covered by the GNU General Public License version 2 or later.

using System.Buffers.Binary;
using TouchWiz.WindowsAI;

static void Require(bool test, string name)
{
    if (!test)
        throw new InvalidOperationException(name);
    Console.WriteLine($"PASS {name}");
}

static byte[] PngHeader(uint width, uint height, int bytes = 33)
{
    var png = new byte[bytes];
    byte[] signature = [137, 80, 78, 71, 13, 10, 26, 10];
    signature.CopyTo(png, 0);
    BinaryPrimitives.WriteUInt32BigEndian(png.AsSpan(8), 13);
    "IHDR"u8.CopyTo(png.AsSpan(12));
    BinaryPrimitives.WriteUInt32BigEndian(png.AsSpan(16), width);
    BinaryPrimitives.WriteUInt32BigEndian(png.AsSpan(20), height);
    return png;
}

byte[] header = PngHeader(128, 128);
using var valid = await PngInput.ReadAsync(new MemoryStream(header));
Require(valid is not null && valid.Position == 0 && valid.ToArray().SequenceEqual(header), "valid header is bounded and rewound");
Require(await PngInput.ReadAsync(new MemoryStream([])) is null, "empty input is rejected");
Require(await PngInput.ReadAsync(new MemoryStream(header[..32])) is null, "truncated header is rejected");
header[0] = 0;
Require(await PngInput.ReadAsync(new MemoryStream(header)) is null, "invalid signature is rejected");
Require(await PngInput.ReadAsync(new MemoryStream(PngHeader(0, 128))) is null, "zero dimension is rejected");
Require(await PngInput.ReadAsync(new MemoryStream(PngHeader(8193, 128))) is null, "excessive edge is rejected");
Require(await PngInput.ReadAsync(new MemoryStream(PngHeader(6000, 6000))) is null, "excessive decoded area is rejected");
using var boundary = await PngInput.ReadAsync(new MemoryStream(PngHeader(64, 64, PngInput.MaxBytes)));
Require(boundary?.Length == PngInput.MaxBytes, "exact byte cap is accepted");
var oversized = new MemoryStream(PngHeader(64, 64, PngInput.MaxBytes + 4096));
Require(await PngInput.ReadAsync(oversized) is null && oversized.Position == PngInput.MaxBytes + 1, "excess input consumes only one byte past limit");
