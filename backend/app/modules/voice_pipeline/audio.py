import io
from dataclasses import dataclass

import av
from fastapi import Request
from python_multipart import MultipartParser
from python_multipart.exceptions import MultipartParseError
from python_multipart.multipart import parse_options_header
from starlette.requests import ClientDisconnect

from .schemas import VoiceError

MAX_AUDIO_BYTES = 2 * 1024 * 1024
MAX_BODY_BYTES = MAX_AUDIO_BYTES + 4096
MAX_DURATION_SECONDS = 20
FORMATS = {
    "audio/webm": ("webm", "matroska", {"opus"}),
    "audio/mp4": ("m4a", "mov", {"aac"}),
    "audio/ogg": ("ogg", "ogg", {"opus"}),
    "audio/wav": ("wav", "wav", {"pcm_s16le"}),
}
MIME_BYTES = {mime.encode(): mime for mime in FORMATS}


@dataclass(frozen=True)
class Audio:
    buffer: io.BytesIO
    mime_type: str

    @property
    def filename(self) -> str:
        return "clip." + FORMATS[self.mime_type.split(";")[0]][0]


def invalid_audio() -> VoiceError:
    return VoiceError(422, "VOICE_INVALID_AUDIO", "Record a supported audio clip of up to 20 seconds.")


async def read_audio(request: Request) -> Audio:
    content_type, params = parse_options_header(request.headers.get("content-type", ""))
    boundary = params.get(b"boundary", b"")
    if content_type != b"multipart/form-data" or not 1 <= len(boundary) <= 70:
        raise invalid_audio()

    audio = io.BytesIO()
    header_name, header_value = bytearray(), bytearray()
    headers: dict[bytes, bytes] = {}
    mime_type = ""
    ended = False
    parts = 0

    def part_begin():
        nonlocal parts
        parts += 1
        if parts != 1:
            raise invalid_audio()

    def field(chunk, start, end):
        header_name.extend(chunk[start:end])

    def value(chunk, start, end):
        header_value.extend(chunk[start:end])

    def header_end():
        name = bytes(header_name).lower()
        if name in headers or name not in {b"content-disposition", b"content-type"}:
            raise invalid_audio()
        headers[name] = bytes(header_value)
        header_name.clear()
        header_value.clear()

    def headers_finished():
        nonlocal mime_type
        disposition, parameters = parse_options_header(headers.get(b"content-disposition", b""))
        media_type, media_params = parse_options_header(headers.get(b"content-type", b""))
        if (
            disposition != b"form-data" or parameters.get(b"name") != b"audio"
            or not parameters.get(b"filename") or media_type not in MIME_BYTES
        ):
            raise invalid_audio()
        if media_params and not (
            media_type in {b"audio/webm", b"audio/ogg"} and media_params == {b"codecs": b"opus"}
        ):
            # Safari can include its actual AAC codec on the MP4 recorder MIME type.
            if media_type != b"audio/mp4" or media_params != {b"codecs": b"mp4a.40.2"}:
                raise invalid_audio()
        mime_type = MIME_BYTES[media_type]
        if b"codecs" in media_params:
            mime_type += ";codecs=" + media_params[b"codecs"].decode("ascii")

    def file_data(chunk, start, end):
        if audio.tell() + end - start > MAX_AUDIO_BYTES:
            raise VoiceError(413, "VOICE_AUDIO_TOO_LARGE", "The recording is too large. Try a shorter clip.")
        audio.write(memoryview(chunk)[start:end])

    def finish():
        nonlocal ended
        ended = True

    parser = MultipartParser(boundary, {
        "on_part_begin": part_begin, "on_header_field": field, "on_header_value": value,
        "on_header_end": header_end, "on_headers_finished": headers_finished,
        "on_part_data": file_data, "on_end": finish,
    }, max_header_count=2, max_header_size=1024)

    try:
        size = 0
        async for chunk in request.stream():
            size += len(chunk)
            if size > MAX_BODY_BYTES:
                raise VoiceError(413, "VOICE_AUDIO_TOO_LARGE", "The recording is too large. Try a shorter clip.")
            parser.write(chunk)
        parser.finalize()
        if not ended or not mime_type or not audio.tell():
            raise invalid_audio()
        audio.seek(0)
        return Audio(audio, mime_type)
    except (MultipartParseError, ClientDisconnect) as error:
        audio.close()
        raise invalid_audio() from error
    except BaseException:
        audio.close()
        raise


def validate_duration(audio: Audio) -> None:
    _, container_format, allowed_codecs = FORMATS[audio.mime_type.split(";")[0]]
    try:
        with av.open(audio.buffer, mode="r", format=container_format) as container:
            if len(container.streams) != 1 or len(container.streams.audio) != 1:
                raise invalid_audio()
            stream = container.streams.audio[0]
            if stream.codec_context.name not in allowed_codecs:
                raise invalid_audio()
            stream.codec_context.thread_count = 1
            if container.duration and container.duration > MAX_DURATION_SECONDS * av.time_base:
                raise invalid_audio()
            decoded = 0.0
            first_time = None
            for frame in container.decode(stream):
                if not 1 <= frame.sample_rate <= 96000 or not 1 <= len(frame.layout.channels) <= 2:
                    raise invalid_audio()
                duration = frame.samples / frame.sample_rate
                decoded += duration
                if frame.time is not None:
                    if first_time is None:
                        first_time = frame.time
                    if frame.time - first_time + duration > MAX_DURATION_SECONDS:
                        raise invalid_audio()
                if decoded > MAX_DURATION_SECONDS:
                    raise invalid_audio()
            if decoded == 0:
                raise invalid_audio()
    except (av.FFmpegError, ValueError, OSError, OverflowError) as error:
        raise invalid_audio() from error
    finally:
        audio.buffer.seek(0)
