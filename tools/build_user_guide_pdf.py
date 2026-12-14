"""docs/user-guide/guide.html을 PDF로 만든다(Edge, 없으면 Chrome의 헤드리스 인쇄).

실행: .venv\\Scripts\\python.exe tools\\build_user_guide_pdf.py [출력 경로]
기본 출력: docs/user-guide/Vial Decapper 사용 가이드.pdf
그림을 다시 찍으려면 먼저 tools\\capture_user_guide.py를 실행한다.

두 번 인쇄한다. 1차 PDF에서 차례 항목(data-heading)의 제목이 몇 쪽에 있는지 QtPdf로 찾고,
그 쪽번호를 차례에 채운 임시 HTML로 2차 인쇄한다. 제목(h1~h3)은 PDF 책갈피로도 들어간다.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GUIDE = ROOT / "docs" / "user-guide" / "guide.html"
DEFAULT_OUT = GUIDE.with_name("Vial Decapper 사용 가이드.pdf")
BROWSERS = (
    Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
    Path(r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"),
    Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
)
TOC_ENTRY = re.compile(r'(<div data-heading="([^"]+)">.*?<b class="pg">)(.*?)(</b>)')


def print_pdf(browser, profile, html, out):
    out.unlink(missing_ok=True)
    # 브라우저가 자식 프로세스로 인쇄를 마치는 경우가 있어, 파일이 생기고 크기가 멈출 때까지 기다린다.
    subprocess.run([str(browser), "--headless=new", "--disable-gpu", "--no-pdf-header-footer",
                    "--generate-pdf-document-outline", f"--user-data-dir={profile}",
                    f"--print-to-pdf={out}", html.as_uri()], check=False, timeout=180)
    size, deadline = -1, time.monotonic() + 60
    while time.monotonic() < deadline:
        if out.exists() and out.stat().st_size == size and size > 0:
            break
        size = out.stat().st_size if out.exists() else -1
        time.sleep(1)
    if not out.exists() or out.stat().st_size == 0:
        sys.exit("PDF를 만들지 못했습니다.")


def page_texts(pdf):
    """PDF 쪽마다 글자를 읽는다. QtPdf가 파일을 잡고 놓지 않으므로 별도 프로세스에서 읽는다."""
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen")
    result = subprocess.run([sys.executable, "-X", "utf8", __file__, "--texts", str(pdf)], env=env,
                            capture_output=True, check=True, timeout=120)
    return json.loads(result.stdout.decode("utf-8"))


def dump_texts(pdf):
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtPdf import QPdfDocument
    app = QGuiApplication([])
    doc = QPdfDocument(app)
    doc.load(pdf)
    texts = [doc.getAllText(i).text() for i in range(doc.pageCount())]
    sys.stdout.buffer.write(json.dumps(texts, ensure_ascii=False).encode("utf-8"))
    sys.stdout.flush()
    os._exit(0)   # Qt 객체 정리 순서 문제를 피하려고 바로 끝낸다


def heading_pages(texts, headings):
    """차례 순서대로, 줄 머리가 제목으로 시작하는 첫 쪽(1부터)을 찾는다. 표지·차례 쪽은 건너뛴다."""
    pages, start = {}, 2
    for heading in headings:
        for index in range(start, len(texts)):
            if any(line.strip().startswith(heading) for line in texts[index].splitlines()):
                pages[heading] = index + 1
                start = index
                break
    return pages


def remove_later(folder):
    """브라우저 자식 프로세스가 프로필 파일을 잠시 더 잡고 있으므로 몇 초 동안 다시 시도해 지운다."""
    for _ in range(15):
        shutil.rmtree(folder, ignore_errors=True)
        if not folder.exists():
            return
        time.sleep(1)
    print(f"임시 폴더를 지우지 못했습니다(나중에 지워도 됨): {folder}")


def main():
    out = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else DEFAULT_OUT
    browser = next((b for b in BROWSERS if b.exists()), None)
    if browser is None:
        sys.exit("Edge/Chrome을 찾지 못했습니다.")
    source = GUIDE.read_text(encoding="utf-8")
    headings = [m.group(2) for m in TOC_ENTRY.finditer(source)]
    work = Path(tempfile.mkdtemp(prefix="vial_guide_build_"))
    try:
        profile = work / "browser_profile"
        first = work / "first.pdf"
        print_pdf(browser, profile, GUIDE, first)
        pages = heading_pages(page_texts(first), headings)
        missing = [h for h in headings if h not in pages]
        if missing:
            print("차례 쪽번호를 찾지 못한 제목:", ", ".join(missing))
        # 이미지 상대 경로가 그대로 통하도록 원본 폴더를 base로 둔 임시 HTML을 만든다.
        filled = TOC_ENTRY.sub(lambda m: m.group(1) + str(pages.get(m.group(2), "")) + m.group(4), source)
        filled = filled.replace("<head>", f'<head>\n<base href="{GUIDE.parent.as_uri()}/">', 1)
        html = work / "guide_numbered.html"
        html.write_text(filled, encoding="utf-8")
        print_pdf(browser, profile, html, out)
    finally:
        remove_later(work)
    final = page_texts(out)
    moved = [h for h, p in pages.items() if heading_pages(final, [h]).get(h) != p]
    if moved:
        print("주의: 2차 인쇄에서 쪽이 바뀐 제목:", ", ".join(moved))
    print(f"저장: {out} ({out.stat().st_size:,} 바이트, {len(final)}쪽)")
    for heading in headings:
        print(f"  {pages.get(heading, '?'):>3}쪽  {heading}")


if __name__ == "__main__":
    if sys.argv[1:2] == ["--texts"]:
        dump_texts(sys.argv[2])
    else:
        main()
