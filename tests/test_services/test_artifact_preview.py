from pathlib import Path

import pytest

from apps.api.app.services.artifact_preview import ArtifactPreviewService, PreviewError


def test_preview_renders_and_reuses_mtime_cache(tmp_path: Path, monkeypatch):
    output = tmp_path / "create_files"
    output.mkdir()
    source = output / "report.docx"
    source.write_bytes(b"document")
    calls: list[list[str]] = []

    def fake_run(args, **_kwargs):
        calls.append(args)
        if args[0] == "soffice":
            (Path(args[args.index("--outdir") + 1]) / "report.pdf").write_bytes(b"pdf")
        else:
            Path(f"{args[-1]}-1.png").write_bytes(b"png")

    monkeypatch.setattr("subprocess.run", fake_run)
    service = ArtifactPreviewService(output_dir=output, cache_dir=tmp_path / "cache")

    assert service.pages_for(source)[0].name == "page-1.png"
    assert service.pages_for(source)[0].name == "page-1.png"
    assert len(calls) == 2


def test_preview_rejects_path_outside_output_dir(tmp_path: Path):
    output = tmp_path / "create_files"
    output.mkdir()
    outside = tmp_path / "outside.docx"
    outside.write_bytes(b"secret")

    with pytest.raises(PreviewError, match="允许的产物目录"):
        ArtifactPreviewService(output_dir=output).pages_for(outside)


def test_preview_rejects_non_office_artifact(tmp_path: Path):
    output = tmp_path / "create_files"
    output.mkdir()
    source = output / "report.pdf"
    source.write_bytes(b"pdf")

    with pytest.raises(PreviewError, match="仅支持"):
        ArtifactPreviewService(output_dir=output).pages_for(source)
