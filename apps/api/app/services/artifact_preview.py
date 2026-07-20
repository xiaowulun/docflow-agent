"""只读 Office 产物预览：docx/pptx 转 PDF 后生成 PNG 缓存。"""

from __future__ import annotations

import hashlib
import subprocess
from pathlib import Path

from config import settings


class PreviewError(RuntimeError):
    """预览无法生成时提供可展示的诊断。"""


class ArtifactPreviewService:
    _ALLOWED_SUFFIXES = {".docx", ".pptx"}

    def __init__(self, *, output_dir: Path | None = None, cache_dir: Path | None = None):
        self._output_dir = (output_dir or settings.output_dir).resolve()
        self._cache_dir = cache_dir or settings.storage_dir / "previews"

    def pages_for(self, artifact_path: str | Path) -> list[Path]:
        source = Path(artifact_path).resolve()
        if not source.is_relative_to(self._output_dir):
            raise PreviewError("预览文件不在允许的产物目录内")
        if source.suffix.lower() not in self._ALLOWED_SUFFIXES:
            raise PreviewError("仅支持 docx 和 pptx 产物预览")
        if not source.is_file():
            raise PreviewError("结果文件不存在")

        cache_key = hashlib.sha256(f"{source}:{source.stat().st_mtime_ns}".encode()).hexdigest()
        target = self._cache_dir / cache_key
        pages = sorted(target.glob("page-*.png"))
        if pages:
            return pages

        target.mkdir(parents=True, exist_ok=True)
        pdf_dir = target / "pdf"
        pdf_dir.mkdir(exist_ok=True)
        try:
            subprocess.run(
                [
                    "soffice",
                    "--headless",
                    "--convert-to",
                    "pdf",
                    "--outdir",
                    str(pdf_dir),
                    str(source),
                ],
                check=True,
                capture_output=True,
                text=True,
                timeout=45,
            )
            pdf = pdf_dir / f"{source.stem}.pdf"
            if not pdf.is_file():
                raise PreviewError("Office 转 PDF 未生成结果")
            subprocess.run(
                ["pdftoppm", "-png", str(pdf), str(target / "page")],
                check=True,
                capture_output=True,
                text=True,
                timeout=45,
            )
        except FileNotFoundError as error:
            raise PreviewError("预览依赖 soffice 或 pdftoppm 未安装") from error
        except subprocess.TimeoutExpired as error:
            raise PreviewError("预览转换超时") from error
        except subprocess.CalledProcessError as error:
            raise PreviewError(error.stderr.strip() or "预览转换失败") from error

        pages = sorted(target.glob("page-*.png"))
        if not pages:
            raise PreviewError("PDF 转图片未生成页面")
        return pages
