/** ****************************************************************************
 * XCommand_Module.c
 *
 * Created on: 2026.02.14
 * Author    : RND. Kang PilSoon.
 * @brief
 *             1. 상위 client 명령 실행함수 처리 모듈
 * @note
 *             1. 최대 USB 명령, RS232/485, TCP/UDP 통신 모듈이 공통으로 사용하는 구조로
 *                설계됨.
 ******************************************************************************/
#include <limits.h>
#include <math.h>
#include <string.h>

#include "XSystemInfo.h"
#include "_10_XCommand_Module.h"
#include "XSystem_DB.h"
#include "TMC429.h"
#include "_04_XDiagnose.h"
#include "_06_XAppControl.h"

// #include "_04_XDiagnose_Def.h"

bool gZCapUpPosSavePending = false;
S32 gZCapUpPosPendingValue = 0;
/* R 후보는 부호를 유지한 DECAP 절대좌표이며 CAP의 목표는 0이다. */
bool gRDecapPosSavePending = false;
S32 gRDecapPosPendingValue = 0;

/* 명령 핸들러는 인자를 검사하고 요청을 등록한다. 구동은 주기 FSM에서 수행한다.
 * 응답 버퍼의 OK/home/Cap 등은 접수 결과이며 완료 상태는 GSTA/SL로 확인한다.
 * useTCP는 통신 경로 구분값이며 일부 진단 출력/도움말은 USB 조건을 사용한다.
 */
const tsXCommandMapping gModuleCommandTable[] =
    {
        /** @note USER CODE BEGIN */

        /*User Command*/
        {0, "GPOS", /*      */ CMD_Handle_GPOS,/*             */ "Pure position query.",/*              */"GPOS Z|R (Z:mm, R:turn)"},
        {0, "TEACH", /*     */ CMD_Handle_TEACH,/*            */ "Set explicit teaching position.",/*   */ "TEACH idx,value (Z:mm, R:turn)"},
        {0, "PGET", /*      */ CMD_Handle_PGET,/*             */ "Read Decapper parameter.",/*          */"PGET idx"},
        {0, "PCONFIG", /*   */ CMD_Handle_PCONFIG,/*          */ "Get API schema/index base.", /*       */"PCONFIG"},

		{0, "GSTATE", /*    */ CMD_Handle_GSTATE,/*           */ "Structured machine state.", /*        */"GSTATE"},
        {0, "GSENSOR", /*   */ CMD_Handle_GSENSOR,/*          */ "Raw sensor inputs.", /*               */ "GSENSOR"},
        {0, "GLR", /*       */ CMD_Handle_GLR,/*              */ "Long-run progress.", /*               */ "GLR"},

		{0, "GSTA", /*      */ CMD_Handle_GSTA, /*            */ "Get the system State.", /*            */ "GSTA"},     // 시스템 상태 반환
        {0, "ST", /*        */ CMD_Handle_GSTA, /*            */ "Get the system State.", /*            */ "ST"},       // 시스템 상태 반환

        /** @note 각 장비에 해당하는 명령어 */
		{0, "SPD", /*       */ CMD_Handle_SPEED, /*           */ "Get/set motor speed percent.", /*		*/ "SPD [1~100]"},
		{0, "SPEED", /*     */ CMD_Handle_SPEED, /*           */ "Get/set motor speed percent.", /*    	*/ "SPEED [1~100]"},

		{0, "HOME", /*      */ CMD_Handle_HOME, /*            */ "Run homing sequence.", /*         	*/ "HOME"}, // Z 원점 탐색 및 Y Forward 복귀 요청

		{0, "STOP", /*      */ CMD_Handle_STOP, /*            */ "Stop all Decapper motion.", /*    	*/ "STOP"}, // 전체 모션 정지 요청
		{0, "PAUSE", /*     */ CMD_Handle_PAUSE, /*           */ "Pause current operation.", /*     	*/ "PAUSE"}, // 자동 동작 일시정지 요청
		{0, "RESUME", /*    */ CMD_Handle_RESUME, /*          */ "Resume paused operation.", /*     	*/ "RESUME"}, // 일시정지 동작 재개 요청

		{0, "DECAP", /*     */ CMD_Handle_DECAP, /*           */ "Run automatic decapping.", /*     	*/ "DECAP"}, // 자동 뚜껑 분리 요청
		{0, "CAP", /*       */ CMD_Handle_CAP, /*             */ "Run automatic capping.", /*       	*/ "CAP"}, // 자동 뚜껑 체결 요청

		/*Debug Command*/
		{1, "SL", /*        */ CMD_Handle_Print_SL, /*        */ "Print SL.", /*                        */ "SL"},       // SL 출력
		{1, "CD", /*        */ CMD_Handle_Print_CD, /*        */ "Print CD.", /*                        */ "CD"},       // CD 출력
		{1, "PL", /*        */ CMD_Handle_Print_PL, /*        */ "Print PL.", /*                        */ "PL <...>"}, // PL 출력

		{1, "ORG", /*       */ CMD_Handle_ORIGIN, /*          */ "Move to origin position.", /*     	*/ "ORG"}, // 기존 원점 좌표로 복귀 요청
		{1, "MOVE", /*      */ CMD_Handle_MOVE, /*            */ "Move Z/R axis.", /*               	*/ "MOVE <R|A> <Z|R> <Z:mm|R:turn>"}, // Z/R 축 상대/절대 위치 이동(2026-11-26: Z mm, R 회전수)
		{1, "READY", /*     */ CMD_Handle_READY, /*            */ "Move Y axis to limit.", /*          	*/ "READY <0|1>"}, // 0: Y Forward, 1: Y Back

		{1, "UDECAP", /*    */ CMD_Handle_UDECAP, /*          */ "Run unit decapping.", /*          	*/ "UDECAP"}, // Z/R 중심의 유닛 분리 시험
		{1, "UCAP", /*      */ CMD_Handle_UCAP, /*            */ "Run unit capping.", /*            	*/ "UCAP"}, // Z/R 중심의 유닛 체결 시험

		{1, "CAPDECAPLR", /**/ CMD_Handle_LongRun, /*         */ "Run long-run test.", /*           	*/ "CAPDECAPLR"}, // 롱런 테스트
		{1, "LR", /*        */ CMD_Handle_LongRun, /*         */ "Run long-run test.", /*           	*/ "LR"}, // 롱런 테스트

		{1, "BGRIP", /*     */ CMD_Handle_BGRIP, /*           */ "Set body gripper output.", /*     	*/ "BGRIP <0|1>"}, // Body 그리퍼 출력 요청
		{1, "CGRIP", /*     */ CMD_Handle_CGRIP, /*           */ "Set cap gripper output.", /*      	*/ "CGRIP <0|1>"}, // Cap 그리퍼 출력 요청
		{1, "GDC", /*       */ CMD_Handle_GDC, /*             */ "CT detect miss count.", /*         */ "GDC [0] (0: clear)"}, // 2026-12-04: CT 미감지 횟수
		{1, "CTIGN", /*     */ CMD_Handle_CTIGN, /*           */ "LR CT ignore mode.", /*            */ "CTIGN [0|1]"}, // 2026-12-07: LR에서 CT 미감지 무시
		{1, "RPOS", /*		*/ CMD_Handle_RPOS, /*            */ "Capture Z/R teaching position.", /*      	*/ "RPOS [Z|R] (default: both)"}, // 기본은 ZCap_UpPos와 RDecapPos를 함께 캡처

        /** @note USER CODE END */
};

const int gModuleCommandCount = sizeof(gModuleCommandTable) / sizeof(tsXCommandMapping);

static int GetParamInt(const tsXParsedData *parsedData, int index, int *out);
static int GetParamFloat(const tsXParsedData *parsedData, int index, float *out);
static bool CMD_RejectIfDecapperBusy(void);

/*==============================================================================
 * Local helpers
 *============================================================================*/
/**
 * @brief 동작 명령의 사전 조건을 확인한다. 오류 또는 대기 아님이면 응답 버퍼에 원인을 기록하고 true를 반환한다.
 * false 뒤에도 실제 접수는 TryRequestAction으로 다시 보호해야 유지보수 작업과의 경쟁을 막을 수 있다.
 */
static bool CMD_RejectIfDecapperBusy(void) {
    if (xSL.isError){
        CDecap_ReportError();
        XBuffer_AddString(xSendMsg, GetErrorCode_char(), NO_COMMA);
        return true;
    }
    if (!CDecap_IsIdle()) {
        XBuffer_AddString(xSendMsg, "BUSY", NO_COMMA);
        return true;
    }

    return false;
}

/**
 * @brief 지정 인덱스의 숫자 인자를 int로 읽어 out에 저장한다.
 * int 범위의 정확한 정수만 허용한다. 1.0처럼 정수와 같은 실수 표기도 받는다.
 */
__attribute__((unused)) static int GetParamInt(const tsXParsedData *parsedData, int index, int *out)
{
    if (parsedData == NULL || out == NULL)
        return NO;

    if (index < 0 || index >= parsedData->ParamCount)
        return NO;

    if (parsedData->Params[index].type == PARAM_TYPE_INT)
    {
        *out = parsedData->Params[index].value._int;
        return YES;
    }

    if (parsedData->Params[index].type == PARAM_TYPE_FLOAT)
    {
        double value = parsedData->Params[index].value._float;
        if (!(value >= INT_MIN && value <= INT_MAX)) return NO;
        int integer = (int)value;
        if (value != integer) return NO;
        *out = integer;
        return YES;
    }

    return NO;
}

/**
 * @brief 지정 인덱스의 숫자 인자를 float로 읽어 out에 저장한다.
 * 정수도 실수로 변환한다. 잘못된 포인터·인덱스·타입은 NO, 성공은 YES이다.
 */
__attribute__((unused)) static int GetParamFloat(const tsXParsedData *parsedData, int index, float *out)
{
    if (parsedData == NULL || out == NULL)
        return NO;

    if (index < 0 || index >= parsedData->ParamCount)
        return NO;

    if (parsedData->Params[index].type == PARAM_TYPE_FLOAT)
    {
        *out = parsedData->Params[index].value._float;
        return YES;
    }

    if (parsedData->Params[index].type == PARAM_TYPE_INT)
    {
        *out = (float)parsedData->Params[index].value._int;
        return YES;
    }

    return NO;
}

/**
 * @brief R DECAP 회전수(바퀴, 소수 첫째 자리까지)를 pulse로 바꾼다. 2026-11-26 사용자 요청.
 * PL/TEACH 57(RDecapPos)은 회전수로 받고, 내부 저장(xPL·EEPROM)과 모션은 그대로 pulse다.
 * 0.1바퀴 = R_PULSE_PER_REV/10 = 23040 pulse. 소수 둘째 자리 이하가 있거나(예: 2.55) 범위를 넘으면 false다.
 * 범위: ±RDECAP_MAX_TURNS(35바퀴, 2026-11-26 사용자 지정, 이전 ±36.4). CAP은 이 값보다 CAP_EXTRA_R_PULSE(1바퀴)
 * 더 돌고 그 시작 좌표(최대 36바퀴)가 TMC429 24비트(±8388607 pulse ≈ ±36.4바퀴)에 들어가야 한다.
 * 부호는 회전 방향 그대로 유지한다(예: -2.5).
 */
static bool RDecap_TurnsToPulse(float turns, S32 *pulse)
{
    float tenths = turns * 10.0f;
    if (!(tenths >= -1000.0f && tenths <= 1000.0f)) return false;   /* NaN·과대값 */
    long rounded = lroundf(tenths);
    if (fabsf(tenths - (float)rounded) > 0.01f) return false;       /* 0.1바퀴 단위만 허용 */
    if (rounded > RDECAP_MAX_TURNS * 10L || rounded < -RDECAP_MAX_TURNS * 10L) return false;
    int64_t value = (int64_t)rounded * (R_PULSE_PER_REV / 10);
    *pulse = (S32)value;
    return true;
}

/**
 * @brief RDecapPos(pulse)를 가장 가까운 0.1바퀴로 반올림해 "2.5", "-0.5" 형식으로 응답 버퍼에 쓴다.
 * RPOS R → SAVE R처럼 0.1바퀴 배수가 아닌 값이 저장돼 있으면 표시만 반올림된다(내부 값은 그대로).
 */
static void RDecap_AddTurns(S32 pulse)
{
    const int64_t tenthPulse = R_PULSE_PER_REV / 10;
    int64_t value = pulse;
    int64_t tenths = (value >= 0 ? value + tenthPulse / 2 : value - tenthPulse / 2) / tenthPulse;
    int64_t magnitude = tenths < 0 ? -tenths : tenths;
    char text[24];
    snprintf(text, sizeof(text), "%s%ld.%ld", tenths < 0 ? "-" : "", (long)(magnitude / 10), (long)(magnitude % 10));
    XBuffer_AddString(xSendMsg, text, NO_COMMA);
}

/* 단위 변환 후 pulse 상한(2026-11-26).
 * COORD: 좌표·이동량·소프트 리미트(TMC429 24비트 XACTUAL/XTARGET, ±8388607).
 * WIDE : 기본 리미트(7, 8)·속도·가속도(14, 15, 19, 20). pulse 정수로 받던 때처럼 32비트 범위를 받는다
 *        (예: R 기본 리미트 공장값 R_Limmit_mm = 11520000 pulse = 50바퀴를 읽어 그대로 다시 써도 거부되지 않게). */
#define CMD_COORD_LIMIT     (8388607)
#define CMD_WIDE_LIMIT      (INT32_MAX)

/**
 * @brief 명령 인자의 Z 값(mm, mm/s, mm/s²)을 pulse 단위로 바꾼다. 2026-11-26 사용자 요청.
 * PC SW·CLI는 Z를 mm로 주고받고, 내부 저장(xPL·EEPROM)·모션·좌표는 그대로 pulse다.
 * 1 mm = Z_PULSE_PER_MM(800) pulse, 가장 가까운 pulse로 반올림한다(1 pulse = 0.00125 mm).
 * 숫자가 아니거나 반올림한 pulse가 ±limit(CMD_COORD_LIMIT/CMD_WIDE_LIMIT)를 넘으면 false다.
 * 범위는 반올림한 뒤 판단한다(PGET 표시값을 그대로 다시 보내면 경계값도 받아지도록).
 */
static bool ZMm_ParamToPulse(const tsXParsedData *parsedData, int index, S32 limit, S32 *pulse)
{
    float mm;
    if (GetParamFloat(parsedData, index, &mm) == NO) return false;
    double value = (double)mm * (double)Z_PULSE_PER_MM;
    double bound = (double)limit + 0.5;                              /* 반올림 결과가 ±limit 이내 */
    if (!(value > -bound && value < bound)) return false;            /* NaN·과대값 */
    *pulse = (S32)lround(value);
    return true;
}

/**
 * @brief Z pulse 값을 mm(소수 셋째 자리까지 반올림, 끝의 0 생략)로 응답 버퍼에 쓴다.
 * 예) 24000 → "30", 26100 → "32.625", -1000 → "-1.25". 0.001 mm 반올림 오차(최대 0.4 pulse)라
 * 같은 값을 다시 보내면 원래 pulse로 돌아온다.
 */
static void ZMm_AddValue(S32 pulse, bool isAddComma)
{
    int64_t scaled = (int64_t)pulse * 1000;
    int64_t milli = (scaled >= 0 ? scaled + Z_PULSE_PER_MM / 2 : scaled - Z_PULSE_PER_MM / 2) / Z_PULSE_PER_MM;
    int64_t magnitude = milli < 0 ? -milli : milli;
    long frac = (long)(magnitude % 1000);
    char text[24];
    int len = snprintf(text, sizeof(text), "%s%ld", milli < 0 ? "-" : "", (long)(magnitude / 1000));
    if (frac != 0 && len > 0 && len < (int)sizeof(text)) {
        char *end = text + len;
        snprintf(end, sizeof(text) - (size_t)len, ".%03ld", frac);
        /* 끝의 0 제거: 32.500 → 32.5 */
        char *last = end + strlen(end) - 1;
        while (last > end && *last == '0') *last-- = '\0';
    }
    XBuffer_AddString(xSendMsg, text, isAddComma);
}

/**
 * @brief R 회전수(바퀴, 바퀴/s, 바퀴/s²)를 R pulse로 바꾼다(MOVE R, PL 리미트·속도·가속도). 2026-11-26 사용자 요청.
 * 1바퀴 = R_PULSE_PER_REV(230400) pulse, 가장 가까운 pulse로 반올림한다. 부호는 회전 방향이다.
 * 숫자가 아니거나 반올림한 pulse가 ±limit(CMD_COORD_LIMIT ≈ ±36.4바퀴 / CMD_WIDE_LIMIT)를 넘으면 false다.
 * PL/TEACH 57(RDecapPos)은 0.1바퀴 단위 검사가 있는 RDecap_TurnsToPulse()를 쓴다.
 */
static bool RTurn_ParamToPulse(const tsXParsedData *parsedData, int index, S32 limit, S32 *pulse)
{
    float turns;
    if (GetParamFloat(parsedData, index, &turns) == NO) return false;
    double value = (double)turns * (double)R_PULSE_PER_REV;
    double bound = (double)limit + 0.5;                              /* 반올림 결과가 ±limit 이내 */
    if (!(value > -bound && value < bound)) return false;            /* NaN·과대값 */
    *pulse = (S32)lround(value);
    return true;
}

/**
 * @brief R pulse 값을 회전수(소수 places자리까지 반올림, 끝의 0 생략)로 응답 버퍼에 쓴다.
 * places 4: GPOS R, RPOS R 위치(0.0001바퀴 = 23 pulse, 표시만 반올림). 예) 576000 → "2.5", -3200 → "-0.0139"
 * places 6: R 리미트·속도·가속도 PGET(2026-11-26). 0.000001바퀴 = 0.23 pulse라 같은 값을 다시 보내면 원래 pulse로 돌아온다.
 *           예) 50000 pulse/s → "0.217014", 300000 pulse/s² → "1.302083"
 */
static void RTurn_AddValue(S32 pulse, int places, bool isAddComma)
{
    int64_t unit = places >= 6 ? 1000000 : 10000;
    int width = places >= 6 ? 6 : 4;
    int64_t scaled = (int64_t)pulse * unit;
    int64_t scaledTurns = (scaled >= 0 ? scaled + R_PULSE_PER_REV / 2 : scaled - R_PULSE_PER_REV / 2) / R_PULSE_PER_REV;
    int64_t magnitude = scaledTurns < 0 ? -scaledTurns : scaledTurns;
    long frac = (long)(magnitude % unit);
    char text[24];
    int len = snprintf(text, sizeof(text), "%s%ld", scaledTurns < 0 ? "-" : "", (long)(magnitude / unit));
    if (frac != 0 && len > 0 && len < (int)sizeof(text)) {
        char *end = text + len;
        snprintf(end, sizeof(text) - (size_t)len, ".%0*ld", width, frac);
        /* 끝의 0 제거: 2.5000 → 2.5 */
        char *last = end + strlen(end) - 1;
        while (last > end && *last == '0') *last-- = '\0';
    }
    XBuffer_AddString(xSendMsg, text, isAddComma);
}

//======================================================================================
// @USER CODE START
//======================================================================================

/*User Command*/
/**
 * @brief GSTA/ST에 기존 상태 5개와 Cap 보유·Body 보유·Vial 감지를 순서대로 기록한다.
 * 2026-12-03: [07] isGripBody는 Body 그리퍼 센서 기준으로 바뀌고, 이전 [07](Forward CT)은 [08] isVialDetect로 옮겼다.
 * Decapper 오류를 공통 오류 값에 동기화한 뒤 보고한다. 동작 완료 여부는 이 상태로 확인한다.
 */
void CMD_Handle_GSTA(const tsXParsedData *parsedData, U08 useTCP){
    CDecap_ReportError();
    if (parsedData->ParamCount == 0) {
        //  ==============================================================================
        // default info.
        /* [01] */ XBuffer_AddInt(xSendMsg, xSL.isBusy, COMMA); //= (!xServoA6.IsStop() && xDoor.IsStop())
        /* [02] */ XBuffer_AddInt(xSendMsg, xSL.isEnable, COMMA);
        /* [03] */ XBuffer_AddInt(xSendMsg, xSL.isHomed, COMMA);
        /* [04] */ XBuffer_AddInt(xSendMsg, xSL.isError, COMMA);
        /* [05] */ XBuffer_AddString(xSendMsg, GetErrorCode_char(), COMMA);
        /* [06] */ XBuffer_AddInt(xSendMsg, xSL.Decapper.isGripCap, COMMA);
        /* [07] */ XBuffer_AddInt(xSendMsg, xSL.Decapper.isGripBody, COMMA);
        /* [08] */ XBuffer_AddInt(xSendMsg, xSL.Decapper.isVialDetect, NO_COMMA);
        //  ==============================================================================
    }
    else {
        SetErrorCode(ERROR_CODE_INVALID_ARGUMENT, __func__, __LINE__);

        XBuffer_AddString(xSendMsg, GetErrorCode_char(), NO_COMMA);

        if (parsedData->Params[0].value._int != '?')
            xParser_HandleError(__func__, PARSER_ERR_INVALID_CMD, 0);
    }
}

/**
 * @brief SPD/SPEED를 처리한다. 인자 없으면 현재 비율 조회, 정수 1~100이면 비율 설정 후 응답한다.
 * 속도 비율은 새 모션 명령에 사용되며 이 명령은 이동 자체를 시작하지 않는다.
 */
void CMD_Handle_SPEED(const tsXParsedData *parsedData, U08 useTCP){
    if (parsedData->ParamCount == 0) {
		XBuffer_AddCommandString(xSendMsg, "SPEED", NO_COMMA);
		XBuffer_AddInt(xSendMsg, (int)CDecap_GetSpeedPercent(), NO_COMMA);
    }
	else if ((parsedData->ParamCount == 1) &&
			 (parsedData->Params[0].type == PARAM_TYPE_INT) &&
			 (parsedData->Params[0].value._int >= 1) &&
			 (parsedData->Params[0].value._int <= 100)) {
		CDecap_SetSpeedPercent((U08)parsedData->Params[0].value._int);
		XBuffer_AddCommandString(xSendMsg, "SPEED", NO_COMMA);
		XBuffer_AddInt(xSendMsg, (int)CDecap_GetSpeedPercent(), NO_COMMA);
	}
    else {
        SetErrorCode(ERROR_CODE_INVALID_ARGUMENT, __func__, __LINE__);
        XBuffer_AddString(xSendMsg, GetErrorCode_char(), NO_COMMA);
		if ((parsedData->ParamCount > 0) &&
			(parsedData->Params[0].value._int != '?'))
            xParser_HandleError(__func__, PARSER_ERR_INVALID_CMD, 0);
    }
}

static void CMD_ReplyInvalidArgument(const tsXParsedData *parsedData, const char *caller, int line) {
    SetErrorCode(ERROR_CODE_INVALID_ARGUMENT, caller, line);
    XBuffer_AddString(xSendMsg, GetErrorCode_char(), NO_COMMA);
    if (parsedData->ParamCount > 0 && parsedData->Params[0].value._int != '?')
        xParser_HandleError(caller, PARSER_ERR_INVALID_CMD, 0);
}

static bool CMD_QueueAction(teXActionType action) {
    if (CMD_RejectIfDecapperBusy()) return false;
    /* 미원점 거절은 BUSY와 구분해 FAIL로 응답한다(접수 함수도 같은 조건으로 거절한다). */
    if (CDecap_ActionNeedsHome(action) && !xSL.isHomed) {
        XBuffer_AddString(xSendMsg, "FAIL", NO_COMMA);
        return false;
    }
    if (CDecap_TryRequestAction(action)) return true;
    XBuffer_AddString(xSendMsg, "BUSY", NO_COMMA);
    return false;
}

/**
 * @brief 인자 없는 HOME을 검사하고 원점 탐색 요청을 등록한다.
 * 응답 home은 접수 의미이며 실제 완료는 GSTA의 Homed/Busy로 확인한다.
 */
void CMD_Handle_HOME(const tsXParsedData *parsedData, U08 useTCP) {
    if (parsedData->ParamCount != 0){
        CMD_ReplyInvalidArgument(parsedData, __func__, __LINE__);
        return;
    }
    if (!CMD_QueueAction(ACTION_HOME)) return;
    gZCapUpPosSavePending = false;
    gRDecapPosSavePending = false;
    XBuffer_AddString(xSendMsg, "home", NO_COMMA);
}

/**
 * @brief 인자 없는 STOP을 독립 정지 요청으로 등록한다.
 * 일반 Busy 검사 없이 오류·동작 중에도 접수하며 실제 정지는 다음 FSM 실행에서 처리한다.
 */
void CMD_Handle_STOP(const tsXParsedData *parsedData, U08 useTCP) {
    if (parsedData->ParamCount != 0){
        CMD_ReplyInvalidArgument(parsedData, __func__, __LINE__);
        return;
    }
    CDecap_RequestStop();
    XBuffer_AddString(xSendMsg, "stop", NO_COMMA);
}

/**
 * @brief CAP/DECAP/LONGRUN 중 일시정지 요청을 접수한다.
 * pause 응답은 접수 결과이며 실제 정지는 제어 주기에서 수행한다.
 */
void CMD_Handle_PAUSE(const tsXParsedData *parsedData, U08 useTCP) {
    if (parsedData->ParamCount != 0){
        CMD_ReplyInvalidArgument(parsedData, __func__, __LINE__);
        return;
    }
    bool accepted = CDecap_TryRequestPause(true);
    XBuffer_AddString(xSendMsg, accepted ? "pause" : "INVALID", NO_COMMA);
}

/**
 * @brief 일시정지가 적용된 뒤에만 재개 요청을 접수한다.
 * resume 응답은 접수 결과이며 이전 동작은 제어 주기에서 재개한다.
 */
void CMD_Handle_RESUME(const tsXParsedData *parsedData, U08 useTCP) {
    if (parsedData->ParamCount != 0){
        CMD_ReplyInvalidArgument(parsedData, __func__, __LINE__);
        return;
    }
    bool accepted = CDecap_TryRequestPause(false);
    XBuffer_AddString(xSendMsg, accepted ? "resume" : "INVALID", NO_COMMA);
}

/**
 * @brief 인자 없는 자동 DECAP 요청을 대기·오류 상태 확인 후 등록한다.
 * HOME 전에는 FAIL로 거절하고(CMD_QueueAction), CT 감지와 실제 구동은 Decapper FSM이 수행한다.
 */
void CMD_Handle_DECAP(const tsXParsedData *parsedData, U08 useTCP) {
    if (parsedData->ParamCount != 0){
        CMD_ReplyInvalidArgument(parsedData, __func__, __LINE__);
        return;
    }
    if (CMD_QueueAction(ACTION_DECAP)){
        XBuffer_AddString(xSendMsg, "Decap", NO_COMMA);
    }
}

/**
 * @brief 인자 없는 자동 CAP 요청을 대기·오류 상태 확인 후 등록한다.
 * 응답은 접수 결과이며 체결·복귀 완료는 상태 조회로 확인한다.
 */
void CMD_Handle_CAP(const tsXParsedData *parsedData, U08 useTCP) {
    if (parsedData->ParamCount != 0){
        CMD_ReplyInvalidArgument(parsedData, __func__, __LINE__);
        return;
    }
    if (CMD_QueueAction(ACTION_CAP)){
        XBuffer_AddString(xSendMsg, "Cap", NO_COMMA);
    }
}


/*Debug Command*/
/**
 * @brief SL 명령으로 공통 상태와 Decapper 센서·모터·오류 상태를 진단 출력한다.
 * SL은 관측값이며 PL 설정이나 CD 요청값과 구분한다.
 */
void CMD_Handle_Print_SL(const tsXParsedData *parsedData, U08 useTCP) {
    if ((useTCP == COMM_USB) &&
        (parsedData->ParamCount == 1) &&
        (parsedData->Params[0].value._int == '?')) {
        return;
    }

    if (parsedData->ParamCount == 0) {
        XBuffer_AddString(xSendMsg,"STATE=",NO_COMMA);
        CMD_Handle_GSTATE(parsedData,useTCP);
        XBuffer_AddString(xSendMsg,";SENSOR=",NO_COMMA);
        CMD_Handle_GSENSOR(parsedData,useTCP);
        if(useTCP!=COMM_USB)return;

        xcprintf(ANSI_TX_LightYellow);
        xprintf("\t======================================================================");
        xprintf("\t                         [ State List : xSL ]                         ");
        xprintf("\t======================================================================");
        xcprintf(ANSI_TX_ORG);

        xcprintf(ANSI_TX_LightCyan);
        xprintf("\t[ Common ]");
        xcprintf(ANSI_TX_ORG);
        xprintf("\t  %-42s : %10.3f sec", "xSL.Time", (double)xSL.Time);
        xprintf("\t  %-42s : %10d", "xSL.isBusy", xSL.isBusy);
        xprintf("\t  %-42s : %10d", "xSL.isError", xSL.isError);
        xprintf("\t  %-42s : %10d", "xSL.isEnable", xSL.isEnable);
        xprintf("\t  %-42s : %10d", "xSL.isHomed", xSL.isHomed);
        xprintf("\t  %-42s : %10d", "xSL.errorCode", xSL.errorCode);
        xprintf("\t  %-42s : %10lu Bytes", "sizeof(tsXStateList)", (unsigned long)sizeof(tsXStateList));

        xcprintf(ANSI_TX_LightGreen);
        xprintf("\t----------------------------------------------------------------------");

        xprintf("\t[ xSL.Decapper ]");
        xprintf("\t  %-42s : %10d", "xSL.Decapper.isGripCap", xSL.Decapper.isGripCap);
        xprintf("\t  %-42s : %10d", "xSL.Decapper.isGripBody", xSL.Decapper.isGripBody);
        xprintf("\t  %-42s : %10d", "xSL.Decapper.isVialDetect", xSL.Decapper.isVialDetect);
        xprintf("\t  %-42s : %10d", "xSL.Decapper.Z_HL_isError", xSL.Decapper.Z_HL_isError);
        xprintf("\t  %-42s : %10d", "xSL.Decapper.Y_FB_isError", xSL.Decapper.Y_FB_isError);
        xprintf("\t  %-42s : %10d", "xSL.Decapper.CT_Cap_Grip_isError", xSL.Decapper.CT_Cap_Grip_isError);
        xprintf("\t  %-42s : %10d", "xSL.Decapper.CT_Body_Grip_isError", xSL.Decapper.CT_Body_Grip_isError);

        xprintf("\t----------------------------------------------------------------------");
        xprintf("\t[ xSL.CDecapping_Sensor ]");
        xprintf("\t  %-42s : %10d", "xSL.CDecapping_Sensor.Z_H_Limit_Sensor", xSL.CDecapping_Sensor.Z_H_Limit_Sensor);
        xprintf("\t  %-42s : %10d", "xSL.CDecapping_Sensor.Z_L_Limit_Sensor", xSL.CDecapping_Sensor.Z_L_Limit_Sensor);
        xprintf("\t  %-42s : %10d", "xSL.CDecapping_Sensor.Y_F_Limit_Sensor", xSL.CDecapping_Sensor.Y_F_Limit_Sensor);
        xprintf("\t  %-42s : %10d", "xSL.CDecapping_Sensor.Y_B_Limit_Sensor", xSL.CDecapping_Sensor.Y_B_Limit_Sensor);
        xprintf("\t  %-42s : %10d", "xSL.CDecapping_Sensor.CT_Body_Grip_Detect_Open", xSL.CDecapping_Sensor.CT_Body_Grip_Detect_Open);
        xprintf("\t  %-42s : %10d", "xSL.CDecapping_Sensor.CT_Body_Grip_Detect_Close", xSL.CDecapping_Sensor.CT_Body_Grip_Detect_Close);
        xprintf("\t  %-42s : %10d", "xSL.CDecapping_Sensor.CT_Cap_Grip_Detect_Open", xSL.CDecapping_Sensor.CT_Cap_Grip_Detect_Open);
        xprintf("\t  %-42s : %10d", "xSL.CDecapping_Sensor.CT_Cap_Grip_Detect_Close", xSL.CDecapping_Sensor.CT_Cap_Grip_Detect_Close);
        xprintf("\t  %-42s : %10d", "xSL.CDecapping_Sensor.CT_Detect_Sensor", xSL.CDecapping_Sensor.CT_Detect_Sensor);

        xprintf("\t----------------------------------------------------------------------");
        xprintf("\t[ Motor Run ]");
        xprintf("\t  %-42s : %10d", "xSL.xZ_Motor_Run.Motor_Run", xSL.xZ_Motor_Run.Motor_Run);
        xprintf("\t  %-42s : %10d", "xSL.xR_Motor_Run.Motor_Run", xSL.xR_Motor_Run.Motor_Run);

        xcprintf(ANSI_TX_LightYellow);
        xprintf("\t======================================================================");
        xcprintf(ANSI_TX_ORG);
    }
    else {
        SetErrorCode(ERROR_CODE_INVALID_ARGUMENT, __func__, __LINE__);
        XBuffer_AddString(xSendMsg, GetErrorCode_char(), NO_COMMA);

        if (parsedData->Params[0].value._int != '?')
            xParser_HandleError(__func__, PARSER_ERR_INVALID_CMD, 0);
    }
}

/**
 * @brief CD 명령으로 Decapper 목표·속도 비율·롱런 및 CT 그리퍼 요청값을 출력한다.
 * 실시간 상태가 아닌 제어 요청 데이터이며 xCDecap 콜백 구조체는 출력 대상에서 제외한다.
 */
void CMD_Handle_Print_CD(const tsXParsedData *parsedData, U08 useTCP) {
    if ((useTCP == COMM_USB) &&
        (parsedData->ParamCount == 1) &&
        (parsedData->Params[0].value._int == '?')) {
        return;
    }

    if (parsedData->ParamCount == 0) {
        XBuffer_AddString(xSendMsg,"TARGET_Z=",NO_COMMA);
        XBuffer_AddInt(xSendMsg,xCD.Decapper.Motor_TargetPos[aZ],NO_COMMA);
        XBuffer_AddString(xSendMsg,";TARGET_R=",NO_COMMA);
        XBuffer_AddInt(xSendMsg,xCD.Decapper.Motor_TargetPos[aR],NO_COMMA);
        XBuffer_AddString(xSendMsg,";SPEED=",NO_COMMA);
        XBuffer_AddInt(xSendMsg,xCD.Decapper.SpeedPercent,NO_COMMA);
        XBuffer_AddString(xSendMsg,";LR=",NO_COMMA);
        CMD_Handle_GLR(parsedData,useTCP);
        if(useTCP!=COMM_USB)return;

        xcprintf(ANSI_TX_LightYellow);
        xprintf("\t======================================================================");
        xprintf("\t                       [ Control Data : xCD ]                         ");
        xprintf("\t======================================================================");
        xcprintf(ANSI_TX_ORG);

        xcprintf(ANSI_TX_LightCyan);
        xprintf("\t[ Common / Header ]");
        xcprintf(ANSI_TX_ORG);
        xprintf("\t  %-42s : %10.3f", "xCD.ID", (double)xCD.ID);
        xprintf("\t  %-42s : %10.3f", "xCD.FilteredData", (double)xCD.FilteredData);
        xprintf("\t  %-42s : %10.3f degC", "xCD.CPU_Temperature", (double)xCD.CPU_Temperature);
        xprintf("\t  %-42s : %10.3f degC", "xCD.BOARD_Temperature", (double)xCD.BOARD_Temperature);
        xprintf("\t  %-42s : %10.0f Bytes", "xCD.SL_Size", (double)xCD.SL_Size);
        xprintf("\t  %-42s : %10.3f sec", "xCD.Time", (double)xCD.Time);
        xprintf("\t  %-42s : %10lu Bytes", "sizeof(tsXControlData)", (unsigned long)sizeof(tsXControlData));

        xcprintf(ANSI_TX_LightMagenta);
        xprintf("\t----------------------------------------------------------------------");
        xprintf("\t[ xCD.Decapper ]");
        xcprintf(ANSI_TX_ORG);
        xprintf("\t  %-42s : %10ld pulse", "xCD.Decapper.Motor_CurPos",
                (long)xCD.Decapper.Motor_CurPos);
        xprintf("\t  %-42s : %10ld pulse", "xCD.Decapper.Motor_TargetPos[Z]",
                (long)xCD.Decapper.Motor_TargetPos[aZ]);
        xprintf("\t  %-42s : %10ld pulse", "xCD.Decapper.Motor_TargetPos[R]",
                (long)xCD.Decapper.Motor_TargetPos[aR]);
        xprintf("\t  %-42s : %10d (%s)", "xCD.Decapper.phaseDecapCap",
                (int)xCD.Decapper.phaseDecapCap,
                (xCD.Decapper.phaseDecapCap == LONGRUN_CAP) ? "CAP" : "DECAP");
        xprintf("\t  %-42s : %10lu", "xCD.Decapper.LongRunCount",
                (unsigned long)xCD.Decapper.LongRunCount);
        xprintf("\t  %-42s : %10u %%", "xCD.Decapper.SpeedPercent",
                (unsigned int)xCD.Decapper.SpeedPercent);
        xprintf("\t  %-42s : %10d", "xCD.Decapper.SystemInfo.isSWLimit",
                xCD.Decapper.SystemInfo.isSWLimit);
        xprintf("\t  %-42s : %10ld", "xCD.Decapper.chMotor", (long)xCD.Decapper.chMotor);

        xprintf("\t  [ Debug Data ]");
        for (int i = 0; i < DEBUG_CD_SIZE; i++) {
            xprintf("\t  %-36s[%2d] : %10d", "xCD.Decapper.debug", i, xCD.Decapper.debug[i]);
        }

        xcprintf(ANSI_TX_LightGreen);
        xprintf("\t----------------------------------------------------------------------");
        xprintf("\t[ xCD.CT : Cap / Body Grip Command ]");
        xcprintf(ANSI_TX_ORG);
        xprintf("\t  %-42s : %10u", "xCD.CT.Body", (unsigned int)xCD.CT.Body);
        xprintf("\t  %-42s : %10u", "xCD.CT.Cap", (unsigned int)xCD.CT.Cap);

        xcprintf(ANSI_TX_LightYellow);
        xprintf("\t======================================================================");
        xcprintf(ANSI_TX_ORG);
    }
    else {
        SetErrorCode(ERROR_CODE_INVALID_ARGUMENT, __func__, __LINE__);
        XBuffer_AddString(xSendMsg, GetErrorCode_char(), NO_COMMA);

        if (parsedData->Params[0].value._int != '?')
            xParser_HandleError(__func__, PARSER_ERR_INVALID_CMD, 0);
    }
}

/**
 * @brief PL 인덱스와 두 번째 인자를 검사하여 해당 RAM 설정값을 갱신한다.
 * 성공 YES, 잘못된 인덱스·값은 NO를 반환한다. 호출부가 유지보수 잠금을 획득해야 한다.
 * EEPROM 저장은 별도 명령이며 이 함수는 모든 설정을 드라이버에 즉시 재적용하는 함수가 아니다.
 */
static int RPL_SetParameter(int index, const tsXParsedData *parsedData)
{
    int value_i;
    float value_f;
    S32 value_z;   /* Z 항목: mm로 받아 ZMm_ParamToPulse()로 바꾼 pulse 값(2026-11-26) */
    S32 value_r;   /* R 리미트·속도·가속도: 바퀴로 받아 RTurn_ParamToPulse()로 바꾼 pulse 값(2026-11-26) */

    switch (index)
    {
    /* --- Diagnose (PL Header) --- */
    case RPL_SET_DG_CPU_TEMP_OVERHEAT:
        if (GetParamFloat(parsedData, 1, &value_f) == NO)
            return NO;

        xPL.Header.DG_CPU_Temperature_Overheat_Criteria = value_f;
        LOG_MSG_SEND("[PL] Set DG_CPU_Temperature_Overheat_Criteria = %.3f", (double)value_f);
        return YES;

    case RPL_SET_DG_CPU_TEMP_ALARM_INTERVAL:
        if (GetParamInt(parsedData, 1, &value_i) == NO || value_i < 0)
            return NO;

        xPL.Header.DG_CPU_Temp_Alarm_Interval_10msec = (U32)value_i;
        LOG_MSG_SEND("[PL] Set DG_CPU_Temp_Alarm_Interval_10msec = %lu",
                     (unsigned long)xPL.Header.DG_CPU_Temp_Alarm_Interval_10msec);
        return YES;

    case RPL_SET_DG_IS_DIAGNOSIS_ENABLED:
        if (GetParamInt(parsedData, 1, &value_i) == NO)
            return NO;

        xPL.Header.DG_IsDiagnosisEnabled = (value_i != 0) ? YES : NO;
        LOG_MSG_SEND("[PL] Set DG_IsDiagnosisEnabled = %d", xPL.Header.DG_IsDiagnosisEnabled);
        return YES;

    case RPL_SET_DG_CLIENT2HOST_LOGMODE:
        if (GetParamInt(parsedData, 1, &value_i) == NO)
            return NO;

        xPL.Header.DG_Client2Host_LogMode = value_i;
        LOG_MSG_SEND("[PL] Set DG_Client2Host_LogMode = %d", xPL.Header.DG_Client2Host_LogMode);
        return YES;

    /* --- Vial Decapper --- */
    case RPL_SET_DECAP_RUN_CUR_Z:
        if (GetParamFloat(parsedData, 1, &value_f) == NO || value_f < 0.0f)
            return NO;
        xPL.Decapper.RunCur[aZ] = value_f;
        return YES;

    case RPL_SET_DECAP_RUN_CUR_R:
        if (GetParamFloat(parsedData, 1, &value_f) == NO || value_f < 0.0f)
            return NO;
        xPL.Decapper.RunCur[aR] = value_f;
        return YES;

    case RPL_SET_DECAP_SEL_MAX_CUR_Z:
        if (GetParamInt(parsedData, 1, &value_i) == NO || value_i < 0 || value_i > 1)
            return NO;
        xPL.Decapper.SelMaxCur[aZ] = value_i;
        return YES;

    case RPL_SET_DECAP_SEL_MAX_CUR_R:
        if (GetParamInt(parsedData, 1, &value_i) == NO || value_i < 0 || value_i > 1)
            return NO;
        xPL.Decapper.SelMaxCur[aR] = value_i;
        return YES;

    case RPL_SET_DECAP_STOP_CUR_RATE_Z:
        if (GetParamInt(parsedData, 1, &value_i) == NO || value_i < 0 || value_i > 100)
            return NO;
        xPL.Decapper.StopCurRate[aZ] = value_i;
        return YES;

    case RPL_SET_DECAP_STOP_CUR_RATE_R:
        if (GetParamInt(parsedData, 1, &value_i) == NO || value_i < 0 || value_i > 100)
            return NO;
        xPL.Decapper.StopCurRate[aR] = value_i;
        return YES;

    case RPL_SET_DECAP_STEP_RESOLUTION:
        if (GetParamInt(parsedData, 1, &value_i) == NO || value_i < 0 || value_i > 8)
            return NO;
        xPL.Decapper.StepResolution = value_i;
        return YES;

    case RPL_SET_DECAP_LIMIT_POS_Z:
        if (!ZMm_ParamToPulse(parsedData, 1, CMD_WIDE_LIMIT, &value_z) || value_z < 0)
            return NO;
        xPL.Decapper.Limit_PosZ = value_z;
        return YES;

    /* 2026-11-26: R 리미트·가속도·속도는 바퀴, 바퀴/s², 바퀴/s로 받아 ×R_PULSE_PER_REV pulse로 저장한다. */
    case RPL_SET_DECAP_LIMIT_POS_R:
        if (!RTurn_ParamToPulse(parsedData, 1, CMD_WIDE_LIMIT, &value_r) || value_r < 0)
            return NO;
        xPL.Decapper.Limit_PosR = value_r;
        return YES;

    case RPL_SET_DECAP_SW_NEG_LIMIT_Z:
        if (!ZMm_ParamToPulse(parsedData, 1, CMD_COORD_LIMIT, &value_z) || value_z >= xPL.Decapper.SwPosLimit[aZ])
            return NO;
        xPL.Decapper.SwNegLimit[aZ] = value_z;
        return YES;

    case RPL_SET_DECAP_SW_POS_LIMIT_Z:
        if (!ZMm_ParamToPulse(parsedData, 1, CMD_COORD_LIMIT, &value_z) || value_z <= xPL.Decapper.SwNegLimit[aZ])
            return NO;
        xPL.Decapper.SwPosLimit[aZ] = value_z;
        return YES;

    case RPL_SET_DECAP_SW_NEG_LIMIT_R:
        if (!RTurn_ParamToPulse(parsedData, 1, CMD_COORD_LIMIT, &value_r) || value_r >= xPL.Decapper.SwPosLimit[aR])
            return NO;
        xPL.Decapper.SwNegLimit[aR] = value_r;
        return YES;

    case RPL_SET_DECAP_SW_POS_LIMIT_R:
        if (!RTurn_ParamToPulse(parsedData, 1, CMD_COORD_LIMIT, &value_r) || value_r <= xPL.Decapper.SwNegLimit[aR])
            return NO;
        xPL.Decapper.SwPosLimit[aR] = value_r;
        return YES;

    case RPL_SET_DECAP_SOFT_LIMIT_ENABLE:
        if (GetParamInt(parsedData, 1, &value_i) == NO || (value_i != 0 && value_i != 1))
            return NO;
        xPL.Decapper.SoftLimitEnable = (U8)value_i;
        return YES;

    /* 2026-11-26: Z 가속도·속도·위치는 mm/s², mm/s, mm로 받아 ×Z_PULSE_PER_MM pulse로 저장한다. 예) PL 52,30 → 24000 pulse */
    case RPL_SET_DECAP_Z_ACC:
        if (!ZMm_ParamToPulse(parsedData, 1, CMD_WIDE_LIMIT, &value_z) || value_z <= 0)
            return NO;
        xPL.Decapper.ZDecapAcc = (U32)value_z;
        return YES;

    case RPL_SET_DECAP_Z_VEL:
        if (!ZMm_ParamToPulse(parsedData, 1, CMD_WIDE_LIMIT, &value_z))
            return NO;
        xPL.Decapper.ZDecapVel = value_z;
        return YES;

    case RPL_SET_DECAP_Z_CAP_UP_POS:
        if (!ZMm_ParamToPulse(parsedData, 1, CMD_COORD_LIMIT, &value_z))
            return NO;
        xPL.Decapper.ZCap_UpPos = value_z;
        return YES;

    case RPL_SET_DECAP_Z_CAP_SIDE_POS:
        if (!ZMm_ParamToPulse(parsedData, 1, CMD_COORD_LIMIT, &value_z))
            return NO;
        xPL.Decapper.ZCap_SidePos = value_z;
        return YES;

    case RPL_SET_DECAP_Z_ORIGIN_POS:
        if (!ZMm_ParamToPulse(parsedData, 1, CMD_COORD_LIMIT, &value_z))
            return NO;
        xPL.Decapper.ZCap_Origin_Position = value_z;
        return YES;

    case RPL_SET_DECAP_R_ACC:
        if (!RTurn_ParamToPulse(parsedData, 1, CMD_WIDE_LIMIT, &value_r) || value_r <= 0)
            return NO;
        xPL.Decapper.RDecapAcc = (U32)value_r;
        return YES;

    case RPL_SET_DECAP_R_VEL:
        if (!RTurn_ParamToPulse(parsedData, 1, CMD_WIDE_LIMIT, &value_r))
            return NO;
        xPL.Decapper.RDecapVel = value_r;
        return YES;

    case RPL_SET_DECAP_R_POS: {
        /* 2026-11-26: 회전수(0.1바퀴 단위)로 받아 pulse로 저장한다. 예) PL 57,2.5 → 576000 pulse */
        float turns;
        S32 pulse;
        if (GetParamFloat(parsedData, 1, &turns) == NO || !RDecap_TurnsToPulse(turns, &pulse))
            return NO;
        xPL.Decapper.RDecapPos = pulse;
        return YES;
    }

    case RPL_SET_DECAP_CAP_R_CUR_PERCENT:
        /* 2026-11-27: CAP R 회전 전류 = PL RunCur[R] × 값 %. 정수 10~100, 예비 칸 ForDebug에 저장(CDecap.h 참고) */
        if (GetParamInt(parsedData, 1, &value_i) == NO ||
            value_i < CAP_R_CUR_PERCENT_MIN || value_i > CAP_R_CUR_PERCENT_MAX)
            return NO;
        xPL.Decapper.ForDebug[PL_DEBUG_CAP_R_CUR_PERCENT] = value_i;
        return YES;

    default:
        return NO;
    }
}

/**
 * @brief 현재 RAM의 공통 및 Decapper PL 설정을 이름·단위와 함께 진단 출력한다.
 * 저장 매체를 다시 읽거나 모터 설정을 변경하지 않는다.
 */
static void RPL_GetParameter(void) {
    xcprintf(ANSI_TX_LightYellow);
    xprintf("\t======================================================================");
    xprintf("\t                     [ Parameter List : xPL ]                         ");
    xprintf("\t======================================================================");
    xcprintf(ANSI_TX_ORG);

    xcprintf(ANSI_TX_LightCyan);
    xprintf("\t[ Header ]");
    xcprintf(ANSI_TX_ORG);
    xprintf("\t  %-42s : %10d", "xPL.Header.ID", xPL.Header.ID);
    xprintf("\t  %-42s : %10d Bytes", "xPL.Header.Size_PL", xPL.Header.Size_PL);
    xprintf("\t  %-42s : %10d Bytes", "xPL.Header.Size_Header", xPL.Header.Size_Header);
    xprintf("\t  %-42s : %10s ver.", "xPL.Header.FW_Version", xSystemInfo.cd_FWVersion_str);
    xprintf("\t  %-42s : %10lu YYMMDD", "xPL.Header.UpdateDate", (unsigned long)xPL.Header.UpdateDate);
    xprintf("\t  %-42s : %10.3f degC", "xPL.Header.DG_CPU_Temp_Overheat_Criteria",
            (double)xPL.Header.DG_CPU_Temperature_Overheat_Criteria);
    xprintf("\t  %-42s : %10lu 10ms", "xPL.Header.DG_CPU_Temp_Alarm_Interval_10ms",
            (unsigned long)xPL.Header.DG_CPU_Temp_Alarm_Interval_10msec);
    xprintf("\t  %-42s : %10d", "xPL.Header.DG_IsDiagnosisEnabled", xPL.Header.DG_IsDiagnosisEnabled);
    xprintf("\t  %-42s : %10d", "xPL.Header.DG_Client2Host_LogMode", xPL.Header.DG_Client2Host_LogMode);
    xprintf("\t  %-42s : %10.3f sec", "xPL.Header.Time", (double)xPL.Header.Time);

    xcprintf(ANSI_TX_LightGreen);
    xprintf("\t----------------------------------------------------------------------");
    xprintf("\t[ Decapper Parameter ]");

    xprintf("\t  [ Motor Current ]");
    xprintf("\t  %-42s : %10.3f A", "xPL.Decapper.RunCur[Z]", (double)xPL.Decapper.RunCur[aZ]);
    xprintf("\t  %-42s : %10.3f A", "xPL.Decapper.RunCur[R]", (double)xPL.Decapper.RunCur[aR]);
    xprintf("\t  %-42s : %10d", "xPL.Decapper.SelMaxCur[Z]", xPL.Decapper.SelMaxCur[aZ]);
    xprintf("\t  %-42s : %10d", "xPL.Decapper.SelMaxCur[R]", xPL.Decapper.SelMaxCur[aR]);
    xprintf("\t  %-42s : %10d %%", "xPL.Decapper.StopCurRate[Z]", xPL.Decapper.StopCurRate[aZ]);
    xprintf("\t  %-42s : %10d %%", "xPL.Decapper.StopCurRate[R]", xPL.Decapper.StopCurRate[aR]);

    xprintf("\t  [ Motor Configuration ]");
    xprintf("\t  %-42s : %10d", "xPL.Decapper.StepResolution", xPL.Decapper.StepResolution);
    xprintf("\t  %-42s : %10s", "xPL.Decapper.SoftLimitEnable",
            xPL.Decapper.SoftLimitEnable ? "ON" : "OFF");

    xprintf("\t  [ Motion Limit ]");
    /* Z 값은 mm(2026-11-26, Z_PULSE_PER_MM), 괄호 안은 내부 pulse */
    xprintf("\t  %-42s : %10.3f mm (%ld pulse)", "xPL.Decapper.Limit_PosZ",
            (double)xPL.Decapper.Limit_PosZ / Z_PULSE_PER_MM, (long)xPL.Decapper.Limit_PosZ);
    xprintf("\t  %-42s : %10.4f turn (%ld pulse)", "xPL.Decapper.Limit_PosR",
            (double)xPL.Decapper.Limit_PosR / R_PULSE_PER_REV, (long)xPL.Decapper.Limit_PosR);
    xprintf("\t  %-42s : %10.3f mm (%ld pulse)", "xPL.Decapper.SwNegLimit[Z]",
            (double)xPL.Decapper.SwNegLimit[aZ] / Z_PULSE_PER_MM, (long)xPL.Decapper.SwNegLimit[aZ]);
    xprintf("\t  %-42s : %10.3f mm (%ld pulse)", "xPL.Decapper.SwPosLimit[Z]",
            (double)xPL.Decapper.SwPosLimit[aZ] / Z_PULSE_PER_MM, (long)xPL.Decapper.SwPosLimit[aZ]);
    xprintf("\t  %-42s : %10.4f turn (%ld pulse)", "xPL.Decapper.SwNegLimit[R]",
            (double)xPL.Decapper.SwNegLimit[aR] / R_PULSE_PER_REV, (long)xPL.Decapper.SwNegLimit[aR]);
    xprintf("\t  %-42s : %10.4f turn (%ld pulse)", "xPL.Decapper.SwPosLimit[R]",
            (double)xPL.Decapper.SwPosLimit[aR] / R_PULSE_PER_REV, (long)xPL.Decapper.SwPosLimit[aR]);

    xprintf("\t  [ Z Capping / Decapping ]");
    xprintf("\t  %-42s : %10.3f mm/s^2", "xPL.Decapper.ZDecapAcc", (double)xPL.Decapper.ZDecapAcc / Z_PULSE_PER_MM);
    xprintf("\t  %-42s : %10.3f mm/s", "xPL.Decapper.ZDecapVel", (double)xPL.Decapper.ZDecapVel / Z_PULSE_PER_MM);
    xprintf("\t  %-42s : %10.3f mm (%ld pulse)", "xPL.Decapper.ZCap_UpPos",
            (double)xPL.Decapper.ZCap_UpPos / Z_PULSE_PER_MM, (long)xPL.Decapper.ZCap_UpPos);
    xprintf("\t  %-42s : %10.3f mm (%ld pulse)", "xPL.Decapper.ZCap_SidePos",
            (double)xPL.Decapper.ZCap_SidePos / Z_PULSE_PER_MM, (long)xPL.Decapper.ZCap_SidePos);
    xprintf("\t  %-42s : %10.3f mm (%ld pulse)", "xPL.Decapper.ZCap_Origin_Position",
            (double)xPL.Decapper.ZCap_Origin_Position / Z_PULSE_PER_MM, (long)xPL.Decapper.ZCap_Origin_Position);

    xprintf("\t  [ R Capping / Decapping ]");
    xprintf("\t  %-42s : %10.6f turn/s^2", "xPL.Decapper.RDecapAcc", (double)xPL.Decapper.RDecapAcc / R_PULSE_PER_REV);
    xprintf("\t  %-42s : %10.6f turn/s", "xPL.Decapper.RDecapVel", (double)xPL.Decapper.RDecapVel / R_PULSE_PER_REV);
    xprintf("\t  %-42s : %10.1f turn (%ld pulse)", "xPL.Decapper.RDecapPos",
            (double)xPL.Decapper.RDecapPos / (double)R_PULSE_PER_REV, (long)xPL.Decapper.RDecapPos);
    xprintf("\t  %-42s : %10d %%", "CAP R current (of RunCur[R])", CAP_R_CUR_PERCENT_OF(&xPL.Decapper));
    xprintf("\t======================================================================");
    xcprintf(ANSI_TX_ORG);
}

/**
 * @brief PL 조회·설정 형식과 항목별 인덱스 및 허용값 안내를 출력한다.
 * 설정 처리는 RPL_SetParameter가 담당하므로 항목 추가 시 두 함수를 함께 맞춘다.
 */
static void RPL_PrintHelp(void){
    xcprintf(ANSI_TX_LightYellow);
    xprintf("\t======================================================================");
    xprintf("\t                            [ PL Help ]                               ");
    xprintf("\t======================================================================");
    xcprintf(ANSI_TX_ORG);

    xprintf("\tPL                 : Print Parameter List.");
    xprintf("\tPL ?               : Print this help.");
    xprintf("\tPL <idx>,<value>   : Set parameter value.");
    xprintf("\t----------------------------------------------------------------------");

    xcprintf(ANSI_TX_LightCyan);
    xprintf("\t[ Settable Parameter Index ]");
    xcprintf(ANSI_TX_ORG);

    xprintf("\t  [Idx] %-50s : %8s : %s", "Parameter", "Current", "Type");
    xprintf("\t----------------------------------------------------------------------");

    /* --- Diagnose (PL Header) --- */
    xprintf("\t  [%2d] %-51s : %8.3f : F32, degC",
            RPL_SET_DG_CPU_TEMP_OVERHEAT,
            "xPL.Header.DG_CPU_Temperature_Overheat_Criteria",
            (double)xPL.Header.DG_CPU_Temperature_Overheat_Criteria);

    xprintf("\t  [%2d] %-51s : %8lu : U32, 10ms",
            RPL_SET_DG_CPU_TEMP_ALARM_INTERVAL,
            "xPL.Header.DG_CPU_Temp_Alarm_Interval_10msec",
            (unsigned long)xPL.Header.DG_CPU_Temp_Alarm_Interval_10msec);

    xprintf("\t  [%2d] %-51s : %8d : int, 0/1",
            RPL_SET_DG_IS_DIAGNOSIS_ENABLED,
            "xPL.Header.DG_IsDiagnosisEnabled",
            xPL.Header.DG_IsDiagnosisEnabled);

    xprintf("\t  [%2d] %-51s : %8d : int",
            RPL_SET_DG_CLIENT2HOST_LOGMODE,
            "xPL.Header.DG_Client2Host_LogMode",
            xPL.Header.DG_Client2Host_LogMode);

    xprintf("\t----------------------------------------------------------------------");
    xprintf("\t[ Decapper Settable Parameter ]");
    xprintf("\t  [%2d] %-51s : %8.3f : F32, A",
            RPL_SET_DECAP_RUN_CUR_Z, "xPL.Decapper.RunCur[Z]", (double)xPL.Decapper.RunCur[aZ]);
    xprintf("\t  [%2d] %-51s : %8.3f : F32, A",
            RPL_SET_DECAP_RUN_CUR_R, "xPL.Decapper.RunCur[R]", (double)xPL.Decapper.RunCur[aR]);
    xprintf("\t  [%2d] %-51s : %8d : int",
            RPL_SET_DECAP_SEL_MAX_CUR_Z, "xPL.Decapper.SelMaxCur[Z]", xPL.Decapper.SelMaxCur[aZ]);
    xprintf("\t  [%2d] %-51s : %8d : int",
            RPL_SET_DECAP_SEL_MAX_CUR_R, "xPL.Decapper.SelMaxCur[R]", xPL.Decapper.SelMaxCur[aR]);
    xprintf("\t  [%2d] %-51s : %8d : int, 0~100 %%",
            RPL_SET_DECAP_STOP_CUR_RATE_Z, "xPL.Decapper.StopCurRate[Z]", xPL.Decapper.StopCurRate[aZ]);
    xprintf("\t  [%2d] %-51s : %8d : int, 0~100 %%",
            RPL_SET_DECAP_STOP_CUR_RATE_R, "xPL.Decapper.StopCurRate[R]", xPL.Decapper.StopCurRate[aR]);
    xprintf("\t  [%2d] %-51s : %8d : int, > 0",
            RPL_SET_DECAP_STEP_RESOLUTION, "xPL.Decapper.StepResolution", xPL.Decapper.StepResolution);
    xprintf("\t  [%2d] %-51s : %8.3f : mm",
            RPL_SET_DECAP_LIMIT_POS_Z, "xPL.Decapper.Limit_PosZ", (double)xPL.Decapper.Limit_PosZ / Z_PULSE_PER_MM);
    xprintf("\t  [%2d] %-51s : %8.4f : turn",
            RPL_SET_DECAP_LIMIT_POS_R, "xPL.Decapper.Limit_PosR", (double)xPL.Decapper.Limit_PosR / R_PULSE_PER_REV);
    xprintf("\t  [%2d] %-51s : %8.3f : mm",
            RPL_SET_DECAP_SW_NEG_LIMIT_Z, "xPL.Decapper.SwNegLimit[Z]", (double)xPL.Decapper.SwNegLimit[aZ] / Z_PULSE_PER_MM);
    xprintf("\t  [%2d] %-51s : %8.3f : mm",
            RPL_SET_DECAP_SW_POS_LIMIT_Z, "xPL.Decapper.SwPosLimit[Z]", (double)xPL.Decapper.SwPosLimit[aZ] / Z_PULSE_PER_MM);
    xprintf("\t  [%2d] %-51s : %8.4f : turn",
            RPL_SET_DECAP_SW_NEG_LIMIT_R, "xPL.Decapper.SwNegLimit[R]", (double)xPL.Decapper.SwNegLimit[aR] / R_PULSE_PER_REV);
    xprintf("\t  [%2d] %-51s : %8.4f : turn",
            RPL_SET_DECAP_SW_POS_LIMIT_R, "xPL.Decapper.SwPosLimit[R]", (double)xPL.Decapper.SwPosLimit[aR] / R_PULSE_PER_REV);
    xprintf("\t  [%2d] %-51s : %8u : U8, 0/1",
            RPL_SET_DECAP_SOFT_LIMIT_ENABLE, "xPL.Decapper.SoftLimitEnable",
            (unsigned int)xPL.Decapper.SoftLimitEnable);
    xprintf("\t  [%2d] %-51s : %8.3f : mm/s^2",
            RPL_SET_DECAP_Z_ACC, "xPL.Decapper.ZDecapAcc", (double)xPL.Decapper.ZDecapAcc / Z_PULSE_PER_MM);
    xprintf("\t  [%2d] %-51s : %8.3f : mm/s",
            RPL_SET_DECAP_Z_VEL, "xPL.Decapper.ZDecapVel", (double)xPL.Decapper.ZDecapVel / Z_PULSE_PER_MM);
    xprintf("\t  [%2d] %-51s : %8.3f : mm",
            RPL_SET_DECAP_Z_CAP_UP_POS, "xPL.Decapper.ZCap_UpPos", (double)xPL.Decapper.ZCap_UpPos / Z_PULSE_PER_MM);
    xprintf("\t  [%2d] %-51s : %8.3f : mm",
            RPL_SET_DECAP_Z_CAP_SIDE_POS, "xPL.Decapper.ZCap_SidePos", (double)xPL.Decapper.ZCap_SidePos / Z_PULSE_PER_MM);
    xprintf("\t  [%2d] %-51s : %8.3f : mm",
            RPL_SET_DECAP_Z_ORIGIN_POS, "xPL.Decapper.ZCap_Origin_Position",
            (double)xPL.Decapper.ZCap_Origin_Position / Z_PULSE_PER_MM);
    xprintf("\t  [%2d] %-51s : %8.6f : turn/s^2",
            RPL_SET_DECAP_R_ACC, "xPL.Decapper.RDecapAcc", (double)xPL.Decapper.RDecapAcc / R_PULSE_PER_REV);
    xprintf("\t  [%2d] %-51s : %8.6f : turn/s",
            RPL_SET_DECAP_R_VEL, "xPL.Decapper.RDecapVel", (double)xPL.Decapper.RDecapVel / R_PULSE_PER_REV);
    xprintf("\t  [%2d] %-51s : %8.1f : turn, 0.1 step (+/-35, CAP +1)",
            RPL_SET_DECAP_R_POS, "xPL.Decapper.RDecapPos (DECAP abs; CAP=0)",
            (double)xPL.Decapper.RDecapPos / (double)R_PULSE_PER_REV);
    xprintf("\t  [%2d] %-51s : %8d : int, %d~%d %% (CAP R rotation)",
            RPL_SET_DECAP_CAP_R_CUR_PERCENT, "CAP R current (of RunCur[R])",
            CAP_R_CUR_PERCENT_OF(&xPL.Decapper), CAP_R_CUR_PERCENT_MIN, CAP_R_CUR_PERCENT_MAX);

    xprintf("\t----------------------------------------------------------------------");
    xprintf("\tExample:");
    xprintf("\t  PL %d,70.0      -> CPU overheat criteria = 70.0 degC", RPL_SET_DG_CPU_TEMP_OVERHEAT);
    xprintf("\t  PL %d,12.5      -> Z decapper velocity = 12.5 mm/s (x%d pulse)", RPL_SET_DECAP_Z_VEL, Z_PULSE_PER_MM);
    xprintf("\t  PL %d,30        -> Z cap upper position = 30 mm", RPL_SET_DECAP_Z_CAP_UP_POS);
    xprintf("\t  PL %d,1         -> Soft limit enable", RPL_SET_DECAP_SOFT_LIMIT_ENABLE);
    xprintf("\t  PL %d,2.5       -> R DECAP rotation = 2.5 turns", RPL_SET_DECAP_R_POS);
    xprintf("\t  PL %d,50        -> CAP R current = 50 %% of RunCur[R]", RPL_SET_DECAP_CAP_R_CUR_PERCENT);
    xcprintf(ANSI_TX_LightYellow);
    xprintf("\t======================================================================");
    xcprintf(ANSI_TX_ORG);
}

/**
 * @brief PL 조회, USB 도움말, 두 인자 설정을 분기한다.
 * 설정 시 대기 상태 확인 후 유지보수 잠금을 잡고 성공·실패 모두 잠금을 해제한다.
 */
void CMD_Handle_Print_PL(const tsXParsedData *parsedData, U08 useTCP) {
    int index;

    /* Help */
    if ((useTCP == COMM_USB) &&
        (parsedData->ParamCount == 1) &&
        (parsedData->Params[0].value._int == '?')) {
        RPL_PrintHelp();
        return;
    }

    /* Set : PL <idx>,<value> */
    if (parsedData->ParamCount == 2) {
        if (!CDecap_IsIdle()){
            XBuffer_AddString(xSendMsg, "BUSY", NO_COMMA);
            return;
        }
        if (GetParamInt(parsedData, 0, &index) == NO) {
            SetErrorCode(ERROR_CODE_INVALID_ARGUMENT, __func__, __LINE__);
            XBuffer_AddString(xSendMsg, GetErrorCode_char(), NO_COMMA);
            xParser_HandleError(__func__, PARSER_ERR_INVALID_CMD, 0);
            return;
        }

        if (!CDecap_BeginMaintenance()){
            XBuffer_AddString(xSendMsg, "BUSY", NO_COMMA);
            return;
        }
        if (RPL_SetParameter(index, parsedData) == NO) {
            CDecap_EndMaintenance();
            SetErrorCode(ERROR_CODE_INVALID_ARGUMENT, __func__, __LINE__);
            XBuffer_AddString(xSendMsg, GetErrorCode_char(), NO_COMMA);
            xParser_HandleError(__func__, PARSER_ERR_INVALID_CMD, 0);
            return;
        }

        gZCapUpPosSavePending = false;
        gRDecapPosSavePending = false;
        CDecap_EndMaintenance();
        XBuffer_AddString(xSendMsg, "OK", NO_COMMA);
        return;
    }

    /* Get */
    if (parsedData->ParamCount == 0) {
        tsXParsedData query={0};
        query.ParamCount=1;query.Params[0].type=PARAM_TYPE_INT;
        for(int index=RPL_SET_DECAP_RUN_CUR_Z;index<=RPL_SET_DECAP_R_POS;index++) {
            if(index!=RPL_SET_DECAP_RUN_CUR_Z)XBuffer_AddString(xSendMsg,";",NO_COMMA);
            query.Params[0].value._int=index;
            CMD_Handle_PGET(&query,useTCP);
        }
        if(useTCP==COMM_USB)RPL_GetParameter();

        return;
    }

    /* Invalid */
    SetErrorCode(ERROR_CODE_INVALID_ARGUMENT, __func__, __LINE__);
    XBuffer_AddString(xSendMsg, GetErrorCode_char(), NO_COMMA);

    if (parsedData->ParamCount > 0 &&
        parsedData->Params[0].value._int != '?') {
        xParser_HandleError(__func__, PARSER_ERR_INVALID_CMD, 0);
    }
}

/**
 * @brief ORG 요청을 등록하여 기존 HOME 좌표계의 Z=0 및 Y Forward 복귀를 실행하게 한다.
 * HOME을 새로 수행하는 명령이 아니며 미원점 상태의 처리는 FSM이 결정한다.
 */
void CMD_Handle_ORIGIN(const tsXParsedData *parsedData, U08 useTCP) {
    if (parsedData->ParamCount != 0){
        CMD_ReplyInvalidArgument(parsedData, __func__, __LINE__);
        return;
    }
    if (CMD_QueueAction(ACTION_ORIGIN)){
        XBuffer_AddString(xSendMsg, "origin", NO_COMMA);
    }
}

/**
 * @brief MOVE의 상대/절대 모드(R/A), 축(Z/R), 값(Z mm, R 회전수)을 pulse로 바꿔 CD에 저장하고 요청한다.
 * 상대 모드의 값은 증분, 절대 모드는 좌표이다. 최종 범위 검사는 실제 이동 발행 단계에서 수행한다.
 */
void CMD_Handle_MOVE(const tsXParsedData *parsedData, U08 useTCP) {
    int mode = 0;
    int axis = 0;
    S32 pulse = 0;

    bool valid = (parsedData->ParamCount == 3) &&
        (GetParamInt(parsedData, 0, &mode) == YES) &&
        (GetParamInt(parsedData, 1, &axis) == YES) &&
        ((mode == 'R') || (mode == 'A')) &&
        ((axis == 'Z') || (axis == 'R'));
    /* 2026-11-26: Z는 mm(×Z_PULSE_PER_MM), R은 회전수(×R_PULSE_PER_REV)로 받는다. 예) MOVE A Z 30, MOVE R R 2.5 */
    if (valid) {
        valid = axis == 'Z' ? ZMm_ParamToPulse(parsedData, 2, CMD_COORD_LIMIT, &pulse)
                            : RTurn_ParamToPulse(parsedData, 2, CMD_COORD_LIMIT, &pulse);
    }

    if (valid) {
        if (CMD_RejectIfDecapperBusy())
            return;

        U08 channel = axis == 'Z' ? aZ : aR;
        teXActionType action;
        if (channel == aZ) {
            action = mode == 'R' ? ACTION_RMOVEZ : ACTION_AMOVEZ;
        }
        else {
            action = mode == 'R' ? ACTION_RROTATE : ACTION_AROTATE;
        }

        taskENTER_CRITICAL();
        bool accepted = CDecap_TryRequestAction(action);
        if (accepted) xCD.Decapper.Motor_TargetPos[channel] = pulse;
        taskEXIT_CRITICAL();
        if (!accepted) {
            XBuffer_AddString(xSendMsg, "BUSY", NO_COMMA);
            return;
        }

        XBuffer_AddString(xSendMsg, "OK", NO_COMMA);
    }
    else {
        SetErrorCode(ERROR_CODE_INVALID_ARGUMENT, __func__, __LINE__);
        XBuffer_AddString(xSendMsg, GetErrorCode_char(), NO_COMMA);
        if ((parsedData->ParamCount > 0) &&
            (parsedData->Params[0].value._int != '?'))
            xParser_HandleError(__func__, PARSER_ERR_INVALID_CMD, 0);
    }
}

/**
 * @brief READY 0은 공압 Y Forward, READY 1은 Y Back 이동을 요청한다.
 * Y는 pulse 위치 제어가 아니며 FSM이 리미트 센서와 타임아웃으로 완료를 판단한다.
 */
void CMD_Handle_READY(const tsXParsedData *parsedData, U08 useTCP) {
    int value;
    if (parsedData->ParamCount != 1 || GetParamInt(parsedData, 0, &value) == NO ||
        (value != 0 && value != 1)){
        CMD_ReplyInvalidArgument(parsedData, __func__, __LINE__);
        return;
    }
    if (CMD_QueueAction(value == 1 ? ACTION_Y_B_MOVE : ACTION_Y_F_MOVE)){
        XBuffer_AddString(xSendMsg, "OK", NO_COMMA);
    }
}

/**
 * @brief Y/Body 자동 준비 과정을 생략하는 유닛 DECAP 시험 요청을 등록한다.
 * 대기·오류 확인 후 접수하며 시험에 필요한 기구 준비는 별도로 되어 있어야 한다.
 * @note HOME 전에는 FAIL로 거절한다(CMD_QueueAction).
 */
void CMD_Handle_UDECAP(const tsXParsedData *parsedData, U08 useTCP) {
    if (parsedData->ParamCount != 0){
        CMD_ReplyInvalidArgument(parsedData, __func__, __LINE__);
        return;
    }
    if (CMD_QueueAction(ACTION_UDECAP)){
        XBuffer_AddString(xSendMsg, "udecap", NO_COMMA);
    }
}

/**
 * @brief Y/Body 자동 준비 과정을 생략하는 유닛 CAP 시험 요청을 등록한다.
 * 대기·오류 확인 후 접수하며 실제 진행은 유닛 FSM이 담당한다.
 * @note HOME 전에는 FAIL로 거절한다(CMD_QueueAction).
 */
void CMD_Handle_UCAP(const tsXParsedData *parsedData, U08 useTCP) {
    if (parsedData->ParamCount != 0){
        CMD_ReplyInvalidArgument(parsedData, __func__, __LINE__);
        return;
    }
    if (CMD_QueueAction(ACTION_UCAP)){
        XBuffer_AddString(xSendMsg, "ucap", NO_COMMA);
    }
}

/**
 * @brief LR/CAPDECAPLR 요청으로 자동 DECAP/CAP(Y·Body 포함) 반복 시험을 시작하게 한다.
 * FSM 진입 시 반복 횟수를 초기화하며 STOP 또는 오류로 종료한다.
 * @note HOME 전(isHomed=0)에는 전원 투입 위치가 0이라 좌표가 기구와 맞지 않으므로 FAIL로 거절한다.
 */
void CMD_Handle_LongRun(const tsXParsedData *p, U08 useTCP) {
    U32 limit=0;
    if (p->ParamCount==1 && p->Params[0].type==PARAM_TYPE_INT &&
        p->Params[0].value._int>=1 && p->Params[0].value._int<=1000000) limit=(U32)p->Params[0].value._int;
    else if(p->ParamCount!=0) {XBuffer_AddString(xSendMsg,"INVALID",NO_COMMA);return;}
    if(CMD_RejectIfDecapperBusy())return;
    if(CDecap_ActionNeedsHome(ACTION_LONGRUN) && !xSL.isHomed){XBuffer_AddString(xSendMsg,"FAIL",NO_COMMA);return;}
    if(!CDecap_TryLongRun(limit)){XBuffer_AddString(xSendMsg,"BUSY",NO_COMMA);return;}
    XBuffer_AddString(xSendMsg,"LR",NO_COMMA);
}

static void CMD_RequestGrip(const tsXParsedData *parsedData, teXActionType action,
                            U08 *request, const char *caller, int line) {
    int value;
    if (parsedData->ParamCount != 1 || GetParamInt(parsedData, 0, &value) == NO ||
        (value != 0 && value != 1)){
        CMD_ReplyInvalidArgument(parsedData, caller, line);
        return;
    }
    if (CMD_RejectIfDecapperBusy()) return;

    taskENTER_CRITICAL();
    bool accepted = CDecap_TryRequestAction(action);
    if (accepted) *request = (U08)value;
    taskEXIT_CRITICAL();
    XBuffer_AddString(xSendMsg, accepted ? "OK" : "BUSY", NO_COMMA);
}

/**
 * @brief BGRIP 0/1을 Body 그리퍼 요청값으로 저장하고 수동 출력 액션을 등록한다.
 * OK는 접수 결과이며 그리퍼 센서 도착을 확인한 응답은 아니다.
 */
void CMD_Handle_BGRIP(const tsXParsedData *parsedData, U08 useTCP) {
    CMD_RequestGrip(parsedData, ACTION_BODY_GRIP, &xCD.CT.Body, __func__, __LINE__);
}

/**
 * @brief CGRIP 0/1을 Cap 그리퍼 요청값으로 저장하고 수동 출력 액션을 등록한다.
 * OK는 접수 결과이며 그리퍼 센서 도착을 확인한 응답은 아니다.
 */
void CMD_Handle_CGRIP(const tsXParsedData *parsedData, U08 useTCP) {
    CMD_RequestGrip(parsedData, ACTION_CAP_GRIP, &xCD.CT.Cap, __func__, __LINE__);
}

/**
 * @brief 요청한 Z/R 현재좌표를 읽어 출력하고 SAVE 후보로 보관한다.
 * RPOS는 Z/R을 함께, RPOS Z/R은 지정한 축을 읽는다. 응답 순서는 Z,R이다.
 * 움직이는 중에도 조회하며 실제 파라미터 반영과 범위 검증은 SAVE에서 수행한다.
 */
void CMD_Handle_RPOS(const tsXParsedData *p, U08 comm) {
    bool captureZ = p->ParamCount == 0;
    bool captureR = p->ParamCount == 0;
    if (p->ParamCount == 1 && p->Params[0].type == PARAM_TYPE_INT){
        int axis = p->Params[0].value._int;
        if (axis != 'Z' && axis != 'R'){
            XBuffer_AddString(xSendMsg, "INVALID", NO_COMMA);
            return;
        }
        captureZ = axis == 'Z';
        captureR = axis == 'R';
    }
    else if (p->ParamCount != 0){
        XBuffer_AddString(xSendMsg, "INVALID", NO_COMMA);
        return;
    }

    if (xSemaphoreTake(xMutex_DecapperMotion, 0) != pdTRUE) {
        XBuffer_AddString(xSendMsg, "BUSY", NO_COMMA);
        return;
    }
    S32 z = captureZ ? CDecap_GetAxisPosition(aZ) : 0; /* 앱 좌표(Z 아래 = +, 2026-11-20) */
    S32 r = captureR ? CDecap_GetAxisPosition(aR) : 0;
    xSemaphoreGive(xMutex_DecapperMotion);
    if (captureZ){
        xCD.Decapper.Motor_CurPos = z;
        gZCapUpPosPendingValue = z;
        gZCapUpPosSavePending = true;
    }
    if (captureR){
        gRDecapPosPendingValue = r;
        gRDecapPosSavePending = true;
    }
    /* 2026-11-26: 응답은 Z mm, R 회전수. SAVE용 후보(gZCapUpPosPendingValue 등)는 pulse 그대로다. */
    if (captureZ) ZMm_AddValue(z, captureR ? COMMA : NO_COMMA);
    if (captureR) RTurn_AddValue(r, 4, NO_COMMA);
}

/* Schema 1 responses are compact command-prefixed CSV on every command transport. */
static bool API_NoArgs(const tsXParsedData *p) {
    if (p->ParamCount == 0) return true;
    XBuffer_AddString(xSendMsg, "INVALID", NO_COMMA);
    return false;
}
void CMD_Handle_PCONFIG(const tsXParsedData *p, U08 comm) {
    if (!API_NoArgs(p)) return;
    XBuffer_AddInt(xSendMsg, 1, COMMA);
    XBuffer_AddInt(xSendMsg, RPL_SET_DECAP_RUN_CUR_Z, NO_COMMA);
}
void CMD_Handle_GPOS(const tsXParsedData *p, U08 comm) {
    if (p->ParamCount!=1 || p->Params[0].type!=PARAM_TYPE_INT ||
        (p->Params[0].value._int!='Z' && p->Params[0].value._int!='R')) {
        XBuffer_AddString(xSendMsg, "INVALID", NO_COMMA); return;
    }
    int axis = p->Params[0].value._int;
    if (xSemaphoreTake(xMutex_DecapperMotion, 0) != pdTRUE) {
        XBuffer_AddString(xSendMsg, "BUSY", NO_COMMA);
        return;
    }
    S32 position = CDecap_GetAxisPosition(axis == 'Z' ? aZ : aR); /* 앱 좌표(Z 아래 = +) */
    xSemaphoreGive(xMutex_DecapperMotion);
    XBuffer_AddString(xSendMsg, axis == 'Z' ? "Z" : "R", COMMA);
    /* 2026-11-26: Z는 mm, R은 회전수로 응답한다. */
    if (axis == 'Z') ZMm_AddValue(position, NO_COMMA);
    else RTurn_AddValue(position, 4, NO_COMMA);
}

static void API_AddParamFloat(float value) {
    char text[32];
    /* Nine significant decimal digits round-trip a 32-bit float. */
    snprintf(text,sizeof(text),"%.9g",(double)value);
    XBuffer_AddString(xSendMsg,text,NO_COMMA);
}

void CMD_Handle_PGET(const tsXParsedData *p, U08 comm) {
    if (p->ParamCount!=1 || p->Params[0].type!=PARAM_TYPE_INT) {
        XBuffer_AddString(xSendMsg,"INVALID",NO_COMMA); return;
    }
    int idx=p->Params[0].value._int;
    if (idx<RPL_SET_DECAP_RUN_CUR_Z || idx>RPL_SET_DECAP_CAP_R_CUR_PERCENT) {
        XBuffer_AddString(xSendMsg,"UNSUPPORTED",NO_COMMA); return;
    }
    XBuffer_AddInt(xSendMsg,idx,COMMA);
    switch(idx-RPL_SET_DECAP_RUN_CUR_Z) {
        case 0: API_AddParamFloat(xPL.Decapper.RunCur[aZ]); break;
        case 1: API_AddParamFloat(xPL.Decapper.RunCur[aR]); break;
        case 2: XBuffer_AddInt(xSendMsg, xPL.Decapper.SelMaxCur[aZ], NO_COMMA); break;
        case 3: XBuffer_AddInt(xSendMsg, xPL.Decapper.SelMaxCur[aR], NO_COMMA); break;
        case 4: XBuffer_AddInt(xSendMsg, xPL.Decapper.StopCurRate[aZ], NO_COMMA); break;
        case 5: XBuffer_AddInt(xSendMsg, xPL.Decapper.StopCurRate[aR], NO_COMMA); break;
        case 6: XBuffer_AddInt(xSendMsg, xPL.Decapper.StepResolution, NO_COMMA); break;
        /* 2026-11-26: Z 항목(7, 9, 10, 14~18)은 mm·mm/s·mm/s²로 응답한다(ZMm_AddValue). */
        case 7: ZMm_AddValue(xPL.Decapper.Limit_PosZ, NO_COMMA); break;
        case 8: RTurn_AddValue(xPL.Decapper.Limit_PosR, 6, NO_COMMA); break;   /* R 리미트·속도·가속도(8, 11, 12, 19, 20)는 바퀴 단위 */
        case 9: ZMm_AddValue(xPL.Decapper.SwNegLimit[aZ], NO_COMMA); break;
        case 10: ZMm_AddValue(xPL.Decapper.SwPosLimit[aZ], NO_COMMA); break;
        case 11: RTurn_AddValue(xPL.Decapper.SwNegLimit[aR], 6, NO_COMMA); break;
        case 12: RTurn_AddValue(xPL.Decapper.SwPosLimit[aR], 6, NO_COMMA); break;
        case 13: XBuffer_AddInt(xSendMsg, xPL.Decapper.SoftLimitEnable, NO_COMMA); break;
        case 14: ZMm_AddValue((S32)xPL.Decapper.ZDecapAcc, NO_COMMA); break;
        case 15: ZMm_AddValue(xPL.Decapper.ZDecapVel, NO_COMMA); break;
        case 16: ZMm_AddValue(xPL.Decapper.ZCap_UpPos, NO_COMMA); break;
        case 17: ZMm_AddValue(xPL.Decapper.ZCap_SidePos, NO_COMMA); break;
        case 18: ZMm_AddValue(xPL.Decapper.ZCap_Origin_Position, NO_COMMA); break;
        case 19: RTurn_AddValue((S32)xPL.Decapper.RDecapAcc, 6, NO_COMMA); break;
        case 20: RTurn_AddValue(xPL.Decapper.RDecapVel, 6, NO_COMMA); break;
        case 21: RDecap_AddTurns(xPL.Decapper.RDecapPos); break; /* 2026-11-26: 회전수(0.1바퀴) */
        case 22: XBuffer_AddInt(xSendMsg, CAP_R_CUR_PERCENT_OF(&xPL.Decapper), NO_COMMA); break; /* 2026-11-27: CAP R 전류 % */
    }
}

void CMD_Handle_TEACH(const tsXParsedData *p, U08 comm) {
    if (p->ParamCount!=2 || p->Params[0].type!=PARAM_TYPE_INT) {
        XBuffer_AddString(xSendMsg,"INVALID",NO_COMMA); return;
    }
    int idx=p->Params[0].value._int;
    S32 value=0;
    bool isZ=idx==RPL_SET_DECAP_Z_CAP_UP_POS || idx==RPL_SET_DECAP_Z_CAP_SIDE_POS || idx==RPL_SET_DECAP_Z_ORIGIN_POS;

    if (!isZ && idx!=RPL_SET_DECAP_R_POS) {
        XBuffer_AddString(xSendMsg,"UNSUPPORTED",NO_COMMA); return;
    }
    if (isZ) {
        /* 2026-11-26: Z 위치는 mm(×Z_PULSE_PER_MM), 예) TEACH 52,30 → 24000 pulse */
        if (!ZMm_ParamToPulse(p,1,CMD_COORD_LIMIT,&value)) { XBuffer_AddString(xSendMsg,"INVALID",NO_COMMA); return; }
    } else {
        /* 2026-11-26: R DECAP 위치는 회전수(0.1바퀴 단위), 예) TEACH 57,2.5 */
        float turns;
        if (GetParamFloat(p,1,&turns)==NO || !RDecap_TurnsToPulse(turns,&value)) {
            XBuffer_AddString(xSendMsg,"INVALID",NO_COMMA); return;
        }
    }
    if (!CDecap_BeginMaintenance()) { XBuffer_AddString(xSendMsg,"BUSY",NO_COMMA); return; }
    if (!CDecap_IsValidTarget(isZ?aZ:aR,value)) {
        CDecap_EndMaintenance();XBuffer_AddString(xSendMsg,"RANGE",NO_COMMA);return;
    }

    bool ok=RPL_SetParameter(idx,p)==YES;
    if(ok){
        gZCapUpPosSavePending=false;
        gRDecapPosSavePending=false;
    }
    CDecap_EndMaintenance();
    XBuffer_AddString(xSendMsg,ok?"OK":"INVALID",NO_COMMA);
}

void CMD_Handle_GSTATE(const tsXParsedData *p, U08 comm) {
    if(!API_NoArgs(p))return;
    CDecap_ReportError();
    XBuffer_AddInt(xSendMsg,xSL.isBusy,COMMA);
    XBuffer_AddInt(xSendMsg,xSL.isHomed,COMMA);
    XBuffer_AddInt(xSendMsg,xSL.isError,COMMA);
    XBuffer_AddInt(xSendMsg,CDecap_IsPaused(),COMMA);
    XBuffer_AddInt(xSendMsg,CDecap_GetPhase(),COMMA);
    XBuffer_AddInt(xSendMsg,CDecap_IsIdle(),COMMA);
    XBuffer_AddString(xSendMsg,GetErrorCode_char(),COMMA);
    XBuffer_AddUInt(xSendMsg,CDecap_GetOperationId(),COMMA);
    XBuffer_AddInt(xSendMsg,CDecap_GetOperationResult(),NO_COMMA);
}
void CMD_Handle_GSENSOR(const tsXParsedData *p, U08 comm) {
    if(!API_NoArgs(p))return;
    /* 2026-11-20 사용자 요청: 리밋(Z H/L, Y F/B)은 보기 편하게 1 = 감지로 응답한다.
     * 내부 xSL 리밋 값(0 = 감지)과 판정 로직은 그대로이며 표기만 반전한다. */
    XBuffer_AddInt(xSendMsg,xSL.CDecapping_Sensor.CT_Detect_Sensor,COMMA);
    XBuffer_AddInt(xSendMsg,!xSL.CDecapping_Sensor.Z_H_Limit_Sensor,COMMA);
    XBuffer_AddInt(xSendMsg,!xSL.CDecapping_Sensor.Z_L_Limit_Sensor,COMMA);
    XBuffer_AddInt(xSendMsg,!xSL.CDecapping_Sensor.Y_F_Limit_Sensor,COMMA);
    XBuffer_AddInt(xSendMsg,!xSL.CDecapping_Sensor.Y_B_Limit_Sensor,COMMA);
    XBuffer_AddInt(xSendMsg,xSL.CDecapping_Sensor.CT_Cap_Grip_Detect_Open,COMMA);
    XBuffer_AddInt(xSendMsg,xSL.CDecapping_Sensor.CT_Cap_Grip_Detect_Close,COMMA);
    XBuffer_AddInt(xSendMsg,xSL.CDecapping_Sensor.CT_Body_Grip_Detect_Open,COMMA);
    XBuffer_AddInt(xSendMsg,xSL.CDecapping_Sensor.CT_Body_Grip_Detect_Close,NO_COMMA);
}
void CMD_Handle_GLR(const tsXParsedData *p, U08 comm) {
    if(!API_NoArgs(p))return;
    XBuffer_AddUInt(xSendMsg,xCD.Decapper.LongRunCount,COMMA);
    XBuffer_AddUInt(xSendMsg,CDecap_GetLongRunLimit(),COMMA);
    XBuffer_AddInt(xSendMsg,xCD.Decapper.phaseDecapCap,COMMA);
    XBuffer_AddInt(xSendMsg,CDecap_IsPaused(),COMMA);
    XBuffer_AddInt(xSendMsg,xSL.isBusy,NO_COMMA);
}
/**
 * @brief 자동 DECAP/CAP 시작 시 CT(바이알) 미감지 횟수를 응답한다(2026-12-04).
 * 응답: miss_count,check_count,ignore_mode. GDC 0은 두 횟수를 지운 뒤 같은 형식으로 응답한다.
 * @note 횟수는 RAM 전용이라 전원을 끄면 0이 된다. ignore_mode는 LR CT 무시 모드(CTIGN, 2026-12-07)다.
 */
void CMD_Handle_GDC(const tsXParsedData *p, U08 comm) {
    U32 miss, check;
    if (p->ParamCount == 1 && p->Params[0].type == PARAM_TYPE_INT && p->Params[0].value._int == 0) {
        CDecap_ResetCtDetectStats();
    }
    else if (!API_NoArgs(p)) return;
    CDecap_GetCtDetectStats(&miss, &check);
    XBuffer_AddUInt(xSendMsg,miss,COMMA);
    XBuffer_AddUInt(xSendMsg,check,COMMA);
    XBuffer_AddInt(xSendMsg,(int)CDecap_GetCtIgnore(),NO_COMMA);
}
/**
 * @brief LR CT 무시 모드를 읽거나 바꾼다(2026-12-07, PC S/W Longrun 체크박스).
 * CTIGN → 현재 값, CTIGN 0|1 → 바꾼 뒤 그 값. 동작 중에도 받으며 다음 LR 절반 시작부터 적용된다.
 * @note 전원을 켜면 0. 단독 DECAP/CAP에는 적용되지 않는다.
 */
void CMD_Handle_CTIGN(const tsXParsedData *p, U08 comm) {
    if (p->ParamCount == 1 && p->Params[0].type == PARAM_TYPE_INT &&
        (p->Params[0].value._int == 0 || p->Params[0].value._int == 1)) {
        CDecap_SetCtIgnore(p->Params[0].value._int == 1);
    }
    else if (!API_NoArgs(p)) return;
    XBuffer_AddInt(xSendMsg,(int)CDecap_GetCtIgnore(),NO_COMMA);
}