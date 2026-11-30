"""
The WAV header.

``output(wav=True)`` fails above 4 GiB,
so the worker writes its own header, then calls ``output`` without a container for the raw samples.
"""

import struct
import uuid

import vapoursynth as vs

WAVE_FORMAT_EXTENSIBLE = 0xFFFE
SUBTYPE_PCM = uuid.UUID("00000001-0000-0010-8000-00aa00389b71").bytes_le
SUBTYPE_FLOAT = uuid.UUID("00000003-0000-0010-8000-00aa00389b71").bytes_le

UNKNOWN_SIZE = 0xFFFFFFFF


def wav_header(node: vs.AudioNode) -> bytes:
    """
    Return the WAV header.
    It matches vspipe while the sizes fit in 32 bits.

    Above 4 GiB, both sizes are ``0xFFFFFFFF``, as ffmpeg writes on a pipe.
    Readers must read to end of file: ``--ignorelength`` (qaac, opusenc) or ``--ignore-chunk-sizes`` (flac).
    """
    size = node.num_samples * node.num_channels * ((node.bits_per_sample + 7) // 8)
    fmt = format_chunk(node)
    riff_size = 4 + 8 + len(fmt) + 8 + size

    if riff_size > UNKNOWN_SIZE:
        riff_size = size = UNKNOWN_SIZE

    return (
        b"RIFF"
        + struct.pack("<I", riff_size)
        + b"WAVEfmt "
        + struct.pack("<I", len(fmt))
        + fmt
        + b"data"
        + struct.pack("<I", size)
    )


def format_chunk(node: vs.AudioNode) -> bytes:
    """A 40-byte WAVEFORMATEXTENSIBLE structure."""
    block_align = node.num_channels * ((node.bits_per_sample + 7) // 8)
    return struct.pack(
        "<HHIIHHHHI16s",
        WAVE_FORMAT_EXTENSIBLE,
        node.num_channels,
        node.sample_rate,
        node.sample_rate * block_align,
        block_align,
        ((node.bits_per_sample + 7) // 8) * 8,
        22,
        node.bits_per_sample,
        node.channel_layout & 0xFFFFFFFF,
        SUBTYPE_FLOAT if node.sample_type == vs.FLOAT else SUBTYPE_PCM,
    )
