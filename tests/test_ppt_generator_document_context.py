import asyncio
from types import SimpleNamespace

from landppt.auth.request_context import current_base_url
from summeryanyfile.generators.ppt_generator import PPTOutlineGenerator


def _generator_with_probe(seen: dict) -> PPTOutlineGenerator:
    generator = PPTOutlineGenerator.__new__(PPTOutlineGenerator)

    def _load_document(file_path, encoding=None):
        # MinerU image links are built here; they must see the request domain.
        seen["base_url"] = current_base_url.get()
        raise RuntimeError("stop after load")

    generator.document_processor = SimpleNamespace(load_document=_load_document)
    return generator


def test_stream_generate_from_file_keeps_request_base_url_in_loader_thread():
    seen: dict = {}
    generator = _generator_with_probe(seen)

    async def _run():
        token = current_base_url.set("https://cloud.example.com")
        try:
            stream = generator.stream_generate_from_file("demo.pdf")
            try:
                async for _ in stream:
                    pass
            except RuntimeError:
                pass
        finally:
            current_base_url.reset(token)

    asyncio.run(_run())

    assert seen["base_url"] == "https://cloud.example.com"
