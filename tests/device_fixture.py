"""Drive the real connection handshake through production receive handling."""
def parameter_snapshot():
    # F/W 2026-11-26 PL 응답 단위: Z 항목(42, 44, 45, 49~53)은 mm·mm/s·mm/s^2, 56(R DECAP)은 0.1바퀴,
    # R 리미트·가속도·속도(43, 46, 47, 54, 55)는 바퀴 6자리(F/W 18:48 빌드).
    # 내부 pulse로는 Z 리미트 160000, 가속 300000, 속도 20000, 캡 위 10000, 캡 옆 15000, R DECAP 576000,
    # R 리미트 ±100000, R 가속 300000, R 속도 20000.
    values = (1.2, 1.2, 0, 0, 30, 30, 4, 200, 0.434028, -200, 200,
              -0.434028, 0.434028, 1, 375, 25, 12.5, 18.75, 0, 1.302083, 0.086806, 2.5)
    return "PL " + ";".join(f"{35+i},{value}" for i, value in enumerate(values))


def ready(window, source="TCP", extended=False, status_poll="GSTATE"):
    """기존 UI 테스트는 GSTATE 응답으로 상태를 주므로 기본은 GSTATE 모드.
    앱 기본값(AUTO_STATUS_POLL = GSTA) 경로는 status_poll="GSTA"와 시뮬레이터 통합 테스트가 확인한다."""
    window.sessions[source].status_poll = status_poll
    client=window.command_client if source=="TCP" else window.serial_client
    client.is_connected=lambda:True
    (window._on_connected if source=="TCP" else window._on_uart_connected)()
    responses=["VERSION 1.0","GSTA 0,1,1,0,E0000,","SPEED SPEED 100",
               "PCONFIG 1,35" if extended else "PCONFIG UNSUPPORTED"]
    if extended:
        first_state = "GSTATE 0,1,0,0,0,1,E0000,0,0" if status_poll == "GSTATE" else "GSTA 0,1,1,0,E0000,0,0"
        responses.extend((first_state, parameter_snapshot(),
                          "GSENSOR 1,0,1,1,0,1,0,1,0"))
    for response in responses:
        window._log_received((response+"\r\n").encode(),source)
    session=window.sessions[source]
    if session.disconnected_during_motion:
        session.request("STOP")
        state = ("GSTATE 0,1,0,0,0,1,E0000,0,0" if extended and status_poll == "GSTATE"
                 else "GSTA 0,1,1,0,E0000")
        window._log_received(f"STOP stop\r\n{state}\r\n".encode(), source)
    return session
