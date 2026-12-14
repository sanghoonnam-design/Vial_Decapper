"""Longrun 실행 기록을 S/W 옆 DATA 폴더에 모듈(IP)별 메모장 파일로 남긴다.

파일 이름: DATA/<IP>_<YYYYmmdd_HHMMSS>.txt (LR 전송 시각).

2026-12-02 사용자 요청: 문제가 생겼을 때 원인을 볼 수 있게 받은 줄을 모두 적는다.
- 사용자 명령과 응답(LR·STOP 등), 장비 알림(LRCOUNT), 자동 조회 응답(GSTA·GLR·GSENSOR·GERD,
  2026-12-03 전에는 GSTATE)
  을 모두 적는다. 자동 조회의 TX 줄만 뺀다(바로 다음 RX 줄과 같은 정보라 크기만 늘어난다).
- 읽기 쉽도록 진행 횟수·DECAP/CAP 구간·오류가 바뀔 때 요약 줄을, 사이클 완료·오류 때 센서 9개
  요약 줄을 함께 적는다.
- 디스크 쓰기는 1초마다 모아서 한 번에 한다(FLUSH_INTERVAL). 오류·종료 줄은 바로 쓴다.
  프로그램이 갑자기 꺼져도 잃는 것은 최대 1초 분량이다.
"""
import os
import sys
from datetime import datetime, timedelta
from pathlib import Path

from ui.device_telemetry import SENSOR_NAMES

DATA_DIR_ENV = "VIAL_DECAPPER_DATA_DIR"   # 테스트 등에서 저장 폴더를 바꿀 때만 쓴다
ERROR_DETAIL_WAIT = 5    # 오류로 끝난 뒤 GERD 상세를 기다리는 최대 시간(초)
CT_FINAL_WAIT = 3        # 끝난 뒤 이번 실행 CT 미감지 요약을 위해 새 GDC를 기다리는 최대 시간(초)
FLUSH_INTERVAL = 1       # 모아 둔 줄을 파일에 쓰는 간격(초)
STATUS_FIELDS = {
    "GSTA": "busy,enable,homed,error,error_code,isGripCap,isGripBody,isVialDetect",
    "GSTATE": "busy,homed,error,paused,phase,idle,error_code,operation_id,result",
}


def data_dir():
    """S/W 옆 DATA 폴더: EXE로 실행하면 EXE가 있는 폴더, 소스로 실행하면 프로젝트 폴더 아래."""
    override = os.environ.get(DATA_DIR_ENV)
    if override:
        return Path(override)
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent / "DATA"
    return Path(__file__).resolve().parent.parent / "DATA"


def elapsed_text(seconds):
    minutes, seconds = divmod(int(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}"


def sensor_text(values):
    """센서 9개를 한 줄로: CT=1 Z+(아래)=0 Z−(HOME)=1 YForward=0 ..."""
    return " ".join(f"{name.replace(' ', '')}={value}" for name, value in zip(SENSOR_NAMES, values))


# LR 시작 때 장비가 알려 준 LR CT 무시 모드(GDC·CTIGN, F/W 2026-12-07)
CT_IGNORE_TEXT = {True: "켜짐 (바이알 미감지여도 계속, 미감지 횟수는 GDC)",
                  False: "꺼짐 (바이알 미감지면 E2820 정지)", None: "미확인(지원하지 않는 F/W일 수 있음)"}


class LongrunRecorder:
    """모듈 하나의 Longrun 한 번을 파일 하나에 적는다. 쓰기 실패 시 그 실행은 기록을 멈추고 한 번만 알린다."""

    def __init__(self, endpoint, folder=data_dir, now=datetime.now, report=lambda message: None):
        self.host, self.port = endpoint
        self.folder, self.now, self.report = folder, now, report
        self.path = None
        self._buffer = []
        self._flushed_at = None
        self._history = 0
        self._progress = None
        self._error = ""
        self._detail = ""
        self._closing = None   # (마지막 줄, 닫을 시각): 오류 상세를 기다리는 중

    @property
    def active(self):
        return self.path is not None

    def begin(self, session, command):
        """LR 전송 직전에 부른다. 이미 기록 중이면 그 파일을 닫고 새로 연다."""
        if self.active:
            self._close("새 LR 시작으로 이전 기록을 닫습니다.")
        started = self.now()
        try:
            folder = Path(self.folder())
            folder.mkdir(parents=True, exist_ok=True)
            path = folder / f"{self.host}_{started:%Y%m%d_%H%M%S}.txt"
            number = 2
            while path.exists():   # 같은 초에 다시 시작한 경우
                path = folder / f"{self.host}_{started:%Y%m%d_%H%M%S}_{number}.txt"
                number += 1
            limit = command.split()[1] if len(command.split()) > 1 else "0"
            status = "GSTA" if session.gsta_only else "GSTATE"   # 자동 상태 조회 명령(2026-12-03부터 GSTA)
            header = (
                "Vial Decapper Longrun 기록\n"
                f"IP       : {self.host}:{self.port}\n"
                f"F/W      : {session.version or '미확인'}\n"
                f"시작     : {started:%Y-%m-%d %H:%M:%S}\n"
                f"명령     : {command} (목표 {'무제한' if limit in {'', '0'} else limit + '회'})\n"
                f"CT 무시  : {CT_IGNORE_TEXT[getattr(session, 'ct_ignore', None)]}\n"
                f"※ 받은 응답을 모두 적습니다(자동 조회 {status}·GLR·GSENSOR·GERD·GDC 포함, 자동 조회 TX 줄 제외).\n"
                f"※ {status}: {STATUS_FIELDS[status]}"
                " · GLR: count,limit,phase,paused,busy · GDC: CT 미감지,확인,무시모드"
                " · GSENSOR: " + ",".join(SENSOR_NAMES) + "\n"
                "※ '진행·오류·센서·종료' 줄은 읽기 쉽게 붙인 요약입니다.\n"
                + "-" * 60 + "\n")
            # 메모장에서 한글이 깨지지 않도록 BOM 있는 UTF-8로 만든다
            path.write_text(header, encoding="utf-8-sig")
        except OSError as error:
            self.report(f"Longrun 기록 파일을 만들지 못했습니다({self.host}): {error}")
            return False
        self.path = path
        self._buffer = []
        self._flushed_at = started
        self._history = len(session.longrun_history)
        self._progress = None
        self._error = session.state.error_code if session.state and session.state.error else ""
        self._detail = session.error_detail
        self._closing = None
        return True

    def line(self, text, urgent=False):
        """한 줄을 모아 둔다. urgent거나 마지막으로 쓴 지 FLUSH_INTERVAL초가 지났으면 파일에 쓴다."""
        if not self.active:
            return
        now = self.now()
        self._buffer.append(f"[{now:%Y-%m-%d %H:%M:%S}.{now.microsecond // 1000:03d}] {text}\n")
        if urgent or now - self._flushed_at >= timedelta(seconds=FLUSH_INTERVAL):
            self.flush()

    def flush(self):
        if not self.active or not self._buffer:
            return
        self._flushed_at = self.now()
        lines, self._buffer = self._buffer, []
        try:
            with self.path.open("a", encoding="utf-8") as output:
                output.writelines(lines)
        except OSError as error:
            path, self.path = self.path, None
            self.report(f"Longrun 기록 쓰기 실패로 기록을 멈춥니다({path}): {error}")

    def update(self, session):
        """세션 상태를 보고 요약 줄을 적고, Longrun이 끝났으면 결과를 적고 닫는다. tick마다 불린다."""
        if not self.active:
            return
        if session.longrun and session.track_longrun:
            count, limit, phase, paused, _ = session.longrun
            key = (count, phase, paused)
            if key != self._progress:
                completed = self._progress is not None and count > self._progress[0]
                self._progress = key
                stage = "일시정지" if paused else "DECAP" if phase == 0 else "CAP"
                self.line(f"진행 {count}/{limit or '∞'} · {stage} · 경과 {elapsed_text(session.longrun_elapsed)}")
                if completed:
                    self._sensor_line(session, f"{count}회 완료")
        code = session.state.error_code if session.state and session.state.error else ""
        if code != self._error:
            self._error = code
            if code:
                self.line(f"오류 발생 {code}", urgent=True)
                self._sensor_line(session, f"오류 {code} 직전", urgent=True)
        if session.error_detail and session.error_detail != self._detail:
            self.line(f"오류 상세 {session.error_detail}", urgent=True)
        self._detail = session.error_detail
        if self._closing is None and not session.track_longrun and len(session.longrun_history) > self._history:
            record = session.longrun_history[-1]
            count = record.count if record.count is not None else "미확인"
            failed = record.error_code and record.error_code != "E0000"
            text = (f"종료 · {record.result} · 완료 {count}/{record.limit or '∞'}"
                    f" · 경과 {elapsed_text(record.elapsed)}" + (f" · 오류 {record.error_code}" if failed else ""))
            # 오류로 끝나면 GERD 상세가 조금 늦게 오므로 최대 ERROR_DETAIL_WAIT초 기다렸다가 닫는다.
            # CT 미감지 횟수(GDC)를 읽는 F/W면 끝난 뒤의 GDC도 최대 CT_FINAL_WAIT초 기다려 요약 줄을 붙인다.
            ct = bool(getattr(session, "ct_monitor", False) and getattr(session, "ct_supported", None)
                      and session.lr_ct_start is not None)
            wait = max(ERROR_DETAIL_WAIT if failed else 0, CT_FINAL_WAIT if ct else 0)
            self._closing = (text, self.now() + timedelta(seconds=wait), failed,
                             session.ct_counts_at if ct else None, ct)
        if self._closing:
            text, deadline, failed, ct_mark, ct = self._closing
            detail_ready = not failed or bool(session.error_detail)
            ct_ready = not ct or session.ct_counts_at != ct_mark
            if (detail_ready and ct_ready) or self.now() >= deadline:
                self._close(text, self._ct_line(session, ct_ready) if ct else None)
                return
        if self.now() - self._flushed_at >= timedelta(seconds=FLUSH_INTERVAL):
            self.flush()

    @staticmethod
    def _ct_line(session, fresh):
        """이번 실행의 CT 미감지 요약 줄(시작 때 GDC와의 차이)."""
        run = session.ct_run()
        if run is None:
            return None
        total = session.ct_counts
        return (f"CT 미감지 (이번 실행) {run[0]}회 / 확인 {run[1]}회 · 장비 누적 {total[0]}회 / {total[1]}회"
                + ("" if fresh else " (종료 뒤 GDC 미확인, 마지막으로 읽은 값)"))

    def _sensor_line(self, session, reason, urgent=False):
        """가장 최근에 읽은 센서 9개를 요약 줄로 적는다(추가 조회 없음; 원본은 RX: GSENSOR 줄)."""
        if session.sensors is not None:
            self.line(f"센서 ({reason}) {sensor_text(session.sensors)}", urgent=urgent)

    def cancel(self, reason):
        """LR이 전송되지 않은 경우 등: 이유를 적고 닫는다."""
        if self.active:
            self._close(reason)

    def _close(self, text, extra=None):
        self.line(text, urgent=extra is None)
        if extra:
            self.line(extra, urgent=True)
        self.path = None
        self._buffer = []
        self._closing = None
