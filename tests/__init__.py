"""테스트 중 Longrun 기록 파일이 프로젝트 DATA 폴더에 쌓이지 않도록 임시 폴더로 돌린다."""
import atexit
import os
import shutil
import tempfile

if not os.environ.get("VIAL_DECAPPER_DATA_DIR"):
    _folder = tempfile.mkdtemp(prefix="vial-decapper-test-data-")
    os.environ["VIAL_DECAPPER_DATA_DIR"] = _folder
    atexit.register(shutil.rmtree, _folder, True)
