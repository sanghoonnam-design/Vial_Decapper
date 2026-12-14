"""Run the actual Decapper FSM with controlled gripper sensor endpoints."""
from pathlib import Path
import os
import subprocess
import sys
import tempfile

base = Path(__file__).resolve().parent
root = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else base.parents[1]
helper = root / "tests/safety/test_motion.py"
namespace = {"__file__": str(helper)}
exec(helper.read_text(encoding="utf-8").split("# COMPILE_AND_RUN")[0], namespace)
code = namespace["code"].split("int main(void)")[0]
code = code.replace("void IOEXP_WriteIObit(U8 a,U8 b){}", "static unsigned outputs; void IOEXP_WriteIObit(U8 a,U8 b){if(b)outputs|=1u<<a;else outputs&=~(1u<<a);}")
custom = "--custom" in sys.argv
if custom:
    override = "#undef BODY_GRIP_WAIT_MS\n#define BODY_GRIP_WAIT_MS 155U\n#undef CAP_UNGRIP_WAIT_MS\n#define CAP_UNGRIP_WAIT_MS 255U\n#undef CAP_GRIP_WAIT_MS\n#define CAP_GRIP_WAIT_MS 355U\n"
    source_start = "\ntsxCDcap xCDecap;\n"
    assert code.count(source_start) == 1
    code = code.replace(source_start, "\n" + override + source_start, 1)
code += "\n#define EXPECT_BODY_TICKS " + ("16" if custom else "100")
code += "\n#define EXPECT_CAP_TICKS " + ("26" if custom else "100")
code += "\n#define EXPECT_UPDWELL_TICKS 100"
code += "\n#define EXPECT_ENGAGE_TICKS " + ("36" if custom else "100")
code += "\n#define EXPECT_GRIP_TIMEOUT_TICKS 500"   # GRIP_SENSOR_TIMEOUT_MS 5000 ms / 10 ms
code += "\n#define EXPECT_SETTLE_TICKS 200"   # BODY_RELEASE_Y_DELAY_MS 2000 ms / 10 ms (2026-12-04, 이전 1000 ms)
code += "\n#define EXPECT_HOME_CAP_TICKS 150" + "\n"  # HOME_GRIP_RELEASE_WAIT_MS 1500 ms / 10 ms
code += r'''
static void prepare(void){
    outputs=0;reset();Step_StartTick=gTriggerCount;
    xSL.isHomed=1;
    xSL.CDecapping_Sensor.CT_Detect_Sensor=1;
    xPL.Decapper.ZCap_Origin_Position=500;
}
static void frame(void){CDecap_Action_Statemachine(xAT);}
static void begin_body(teFSM_Decapper phase){
    prepare();sPhase=phase;xSL.isBusy=1;CDecapping_Step=CDecapping_Body_Grip;
    xSL.CDecapping_Sensor.CT_Body_Grip_Detect_Open=1;
    xSL.CDecapping_Sensor.CT_Body_Grip_Detect_Close=0;
    frame();
}
static void begin_release(teFSM_Decapper phase){
    prepare();sPhase=phase;xSL.isBusy=1;CDecapping_Step=CDecapping_Move_PrevR;
    xSL.CDecapping_Sensor.CT_Cap_Grip_Detect_Open=0;
    xSL.CDecapping_Sensor.CT_Cap_Grip_Detect_Close=0;
    frame();
}
int main(void){
    for(int variant=0;variant<2;variant++){
        teFSM_Decapper phase=variant?DFSM_DECAP:DFSM_CAP;
        begin_body(phase);
        xSL.CDecapping_Sensor.CT_Body_Grip_Detect_Open=0;
        gTriggerCount=EXPECT_BODY_TICKS-1;frame();
        CHECK("Body grip minimum dwell blocks Z/R even with a ready sensor",moveCount==0 && (outputs&3u)==0);
        xSL.CDecapping_Sensor.CT_Body_Grip_Detect_Open=1;
        gTriggerCount=EXPECT_BODY_TICKS;frame();
        CHECK("Body Open still on blocks Z/R after dwell",moveCount==0 && (outputs&3u)==0);
        xSL.CDecapping_Sensor.CT_Body_Grip_Detect_Open=0;
        xSL.CDecapping_Sensor.CT_Body_Grip_Detect_Close=1;frame();
        CHECK("Body Close on does not qualify as holding a vial",moveCount==0 && (outputs&3u)==0);
        xSL.CDecapping_Sensor.CT_Body_Grip_Detect_Close=0;frame();
        CHECK("Body Open and Close both off start the Z approach with Y untouched",moveCount==1 && lastMove.Axis==aZ && (outputs&3u)==0);
        begin_body(phase);gTriggerCount=EXPECT_BODY_TICKS+500;frame();
        CHECK("missing Body confirmation faults without moving Z/R or Y",errorCode==2880 && moveCount==0 && (outputs&3u)==0);
        const char *detail = CDecap_GetFaultDetail();
        CHECK("Body hold fault shows observed and expected bits",
              detail && strstr(detail,"Open=1 Close=0") && strstr(detail,"expected 0/0"));
    }
    for(int variant=0;variant<2;variant++){
        teFSM_Decapper phase=variant?DFSM_UCAP:DFSM_CAP;
        begin_release(phase);
        xSL.CDecapping_Sensor.CT_Cap_Grip_Detect_Open=1;
        gTriggerCount=EXPECT_CAP_TICKS-1;frame();
        CHECK("Cap release minimum dwell blocks Z even with Open on",moveCount==0);
        xSL.CDecapping_Sensor.CT_Cap_Grip_Detect_Open=0;
        gTriggerCount=EXPECT_CAP_TICKS;frame();
        CHECK("Cap release waits for Open after dwell",moveCount==0);
        xSL.CDecapping_Sensor.CT_Cap_Grip_Detect_Open=1;
        xSL.CDecapping_Sensor.CT_Cap_Grip_Detect_Close=1;frame();
        CHECK("contradictory Cap sensors cannot release Z",moveCount==0);
        xSL.CDecapping_Sensor.CT_Cap_Grip_Detect_Close=0;frame();
        CHECK("Cap Open on and Close off permit one Z return",moveCount==1 && lastMove.Axis==aZ && lastMove.Pos==500);
        begin_release(phase);gTriggerCount=EXPECT_CAP_TICKS+500;frame();
        CHECK("missing Cap opening faults before any Z return",errorCode==2870 && moveCount==0);
        const char *detail = CDecap_GetFaultDetail();
        CHECK("Cap release fault shows observed and expected bits",
              detail && strstr(detail,"Open=0 Close=0") && strstr(detail,"expected 1/0"));
        begin_release(phase);CDecap_RequestStop();frame();
        gTriggerCount+=1000;frame();
        CHECK("STOP cancels Cap opening wait without a late Z move",sPhase==DFSM_IDLE && moveCount==0);
    }
    begin_release(DFSM_CAP);
    xSL.CDecapping_Sensor.CT_Cap_Grip_Detect_Open=1;
    xAT=ACTION_PAUSE;frame();
    gTriggerCount=700;frame();
    xAT=ACTION_RESUME;frame();
    gTriggerCount=700+EXPECT_CAP_TICKS-1;frame();
    CHECK("pause time is excluded from Cap minimum dwell",moveCount==0 && !xSL.isError);
    gTriggerCount++;frame();
    CHECK("resume finishes the remaining Cap dwell",moveCount==1 && !xSL.isError);
    prepare();gTriggerCount=UINT32_MAX-5;Step_StartTick=gTriggerCount;sPhase=DFSM_CAP;xSL.isBusy=1;
    CDecapping_Step=CDecapping_Move_PrevR;frame();
    xSL.CDecapping_Sensor.CT_Cap_Grip_Detect_Open=1;
    gTriggerCount+=EXPECT_CAP_TICKS-1;frame();
    CHECK("tick wrap preserves the Cap release dwell",moveCount==0);
    gTriggerCount++;frame();
    CHECK("tick wrap permits Z when the full dwell has elapsed",moveCount==1);
    for(int variant=0;variant<2;variant++){
        prepare();sPhase=variant?DFSM_UDECAP:DFSM_DECAP;xSL.isBusy=1;
        CDecapping_Step=CDecapping_sData_Decapping;
        xPL.Decapper.RDecapPos=1000;xPL.Decapper.ZCap_UpPos=2000;
        previousTime[SUB_CAPPING]=0;
        gTriggerCount=EXPECT_ENGAGE_TICKS-1;frame();
        CHECK("Cap grip minimum dwell delays rotation and Z movement",moveCount==0);
        xSL.CDecapping_Sensor.CT_Cap_Grip_Detect_Close=1;
        gTriggerCount++;frame();
        CHECK("Cap grip that closed empty (Close=1) blocks rotation and Z",moveCount==0 && !xSL.isError);
        xSL.CDecapping_Sensor.CT_Cap_Grip_Detect_Close=0;frame();
        CHECK("Cap held (Open=0 Close=0) starts the rotation and Z together",moveCount==2);
        prepare();sPhase=variant?DFSM_UDECAP:DFSM_DECAP;xSL.isBusy=1;
        CDecapping_Step=CDecapping_sData_Decapping;previousTime[SUB_CAPPING]=0;
        xSL.CDecapping_Sensor.CT_Cap_Grip_Detect_Close=1;
        gTriggerCount=EXPECT_ENGAGE_TICKS+EXPECT_GRIP_TIMEOUT_TICKS;frame();
        CHECK("missing cap grip faults with E2872 before any rotation",errorCode==2872 && moveCount==0);
    }
    /* 작업 후: Z 복귀까지 Body를 잡고 있다가 풀고, 해제 완료(열림 확인) 뒤 2초 더 기다려 Y 전진(2026-11-25, 2026-12-04부터 2초) */
    for(int variant=0;variant<2;variant++){
        prepare();sPhase=variant?DFSM_DECAP:DFSM_CAP;xSL.isBusy=1;CDecapping_Step=CDecapping_Move_PrevZ;
        outputs=(1u<<AIR_CT_BODY_GRIP_PIN);gTriggerCount=900;previousTime[SUB_CAP_UNGRIP_WAIT]=0;
        xSL.CDecapping_Sensor.CT_Cap_Grip_Detect_Open=1;frame();
        CHECK("Z return starts with the Body still gripped",moveCount==1 && lastMove.Axis==aZ && (outputs&(1u<<AIR_CT_BODY_GRIP_PIN)) && (outputs&3u)==0);
        prepare();sPhase=variant?DFSM_DECAP:DFSM_CAP;xSL.isBusy=1;CDecapping_Step=CDecapping_Move_PrevY;
        outputs=(1u<<AIR_CT_BODY_GRIP_PIN);gTriggerCount=1000;Step_StartTick=gTriggerCount;frame();
        CHECK("Z return complete releases the Body before any Y output",
              !(outputs&(1u<<AIR_CT_BODY_GRIP_PIN)) && (outputs&(1u<<AIR_CT_BODY_UNGRIP_PIN)) && (outputs&3u)==0);
        gTriggerCount+=EXPECT_BODY_TICKS;frame();
        CHECK("Y Forward waits until the Body opening is confirmed",(outputs&3u)==0 && CDecapping_Step==CDecapping_Body_Release);
        xSL.CDecapping_Sensor.CT_Body_Grip_Detect_Open=1;frame();
        CHECK("Body opening confirmation starts the extra settle wait",(outputs&3u)==0 && CDecapping_Step==CDecapping_Body_Release_Settle);
        gTriggerCount+=EXPECT_SETTLE_TICKS-1;frame();
        CHECK("Y Forward waits the extra 2 s after the Body release",(outputs&3u)==0);
        gTriggerCount++;frame();
        CHECK("Y Forward starts 2 s after the Body release completes",(outputs&(1u<<Y_PIN_F_CONTROLLER)) && !(outputs&(1u<<Y_PIN_B_CONTROLLER)));
        prepare();sPhase=variant?DFSM_DECAP:DFSM_CAP;xSL.isBusy=1;CDecapping_Step=CDecapping_Move_PrevY;
        gTriggerCount=1000;Step_StartTick=gTriggerCount;frame();
        xSL.CDecapping_Sensor.CT_Body_Grip_Detect_Open=1;frame();
        CHECK("confirmed Body Open still waits the extra 2 s before Y",(outputs&3u)==0 && CDecapping_Step==CDecapping_Body_Release_Settle);
        gTriggerCount+=EXPECT_SETTLE_TICKS;frame();
        CHECK("confirmed Body Open moves Y after the extra 2 s",(outputs&(1u<<Y_PIN_F_CONTROLLER)) && !xSL.isError);
        prepare();sPhase=variant?DFSM_DECAP:DFSM_CAP;xSL.isBusy=1;CDecapping_Step=CDecapping_Move_PrevY;
        gTriggerCount=1000;Step_StartTick=gTriggerCount;frame();
        gTriggerCount+=EXPECT_BODY_TICKS+EXPECT_GRIP_TIMEOUT_TICKS-1;frame();
        CHECK("Body release keeps waiting until its time limit",!xSL.isError && (outputs&3u)==0);
        gTriggerCount++;frame();
        CHECK("Body release not confirmed faults with E2882 and Y untouched",errorCode==2882 && (outputs&3u)==0);
        if(variant){
            prepare();sPhase=DFSM_DECAP;xSL.isBusy=1;CDecapping_Step=CDecapping_Move_PrevY;
            xSL.CDecapping_Sensor.CT_Cap_Grip_Detect_Close=1;gTriggerCount=1000;Step_StartTick=gTriggerCount;frame();
            CHECK("cap lost after DECAP faults with E2873 before releasing the Body",errorCode==2873 && !(outputs&(1u<<AIR_CT_BODY_UNGRIP_PIN)));
        }
    }
    /* PAUSE 시간은 추가 2초 대기에서 빠진다 */
    prepare();sPhase=DFSM_CAP;xSL.isBusy=1;CDecapping_Step=CDecapping_Move_PrevY;
    gTriggerCount=1000;Step_StartTick=gTriggerCount;frame();
    xSL.CDecapping_Sensor.CT_Body_Grip_Detect_Open=1;frame();
    xAT=ACTION_PAUSE;frame();
    gTriggerCount+=500;frame();
    xAT=ACTION_RESUME;frame();
    gTriggerCount+=EXPECT_SETTLE_TICKS-1;frame();
    CHECK("pause time is excluded from the Body release settle wait",(outputs&3u)==0 && !xSL.isError);
    gTriggerCount++;frame();
    CHECK("resume finishes the remaining settle wait and moves Y",(outputs&(1u<<Y_PIN_F_CONTROLLER)) && !xSL.isError);
    xAT=ACTION_NONE;
    /* 새 순서: 시작 시 오류로 잡힌 채 남은 Body를 먼저 풀고 나서 Y 후진 */
    prepare();sPhase=DFSM_DECAP;xSL.isBusy=1;CDecapping_Step=CDecapping_Idle;
    outputs=(1u<<AIR_CT_BODY_GRIP_PIN);gTriggerCount=2000;frame();
    CHECK("start releases a held Body before pulling Y back",
          !(outputs&(1u<<AIR_CT_BODY_GRIP_PIN)) && (outputs&(1u<<AIR_CT_BODY_UNGRIP_PIN)) && (outputs&3u)==0);
    gTriggerCount+=EXPECT_BODY_TICKS;frame();
    CHECK("Y Back waits for the Body opening at start",(outputs&3u)==0);
    xSL.CDecapping_Sensor.CT_Body_Grip_Detect_Open=1;frame();
    CHECK("Y Back starts after the release dwell, Body grip only after Y Back",
          (outputs&(1u<<Y_PIN_B_CONTROLLER)) && !(outputs&(1u<<AIR_CT_BODY_GRIP_PIN)) && moveCount==0);
    /* CAP 시작: 뚜껑을 물고 있지 않으면(0/0 아님) 아무것도 움직이지 않고 E2874 */
    for(int variant=0;variant<2;variant++){
        prepare();sPhase=variant?DFSM_UCAP:DFSM_CAP;xSL.isBusy=1;CDecapping_Step=CDecapping_Idle;
        xSL.CDecapping_Sensor.CT_Cap_Grip_Detect_Open=1;outputs=0;gTriggerCount=8000;frame();
        CHECK("CAP without a cap faults with E2874 before any output or move",errorCode==2874 && moveCount==0 && outputs==0);
    }
    /* CAP: Z가 Up 위치에 도착한 뒤 CAP_UP_DWELL_MS 동안 회전·하강하지 않는다 */
    for(int variant=0;variant<2;variant++){
        prepare();sPhase=variant?DFSM_UCAP:DFSM_CAP;xSL.isBusy=1;CDecapping_Step=CDecapping_sData_Capping;
        xPL.Decapper.ZCap_UpPos=2000;xPL.Decapper.ZCap_SidePos=1000;position[aZ]=2000;position[aR]=500;
        gTriggerCount=5000;Step_StartTick=gTriggerCount;frame();
        CHECK("CAP Z arrival at Up starts the dwell without moving R/Z",moveCount==0 && CDecapping_Step==CDecapping_Cap_UpWait);
        gTriggerCount+=EXPECT_UPDWELL_TICKS-1;frame();
        CHECK("CAP Up dwell blocks rotation and descent",moveCount==0);
        gTriggerCount++;frame();
        CHECK("after the Up dwell R rotates to 0 and Z descends together",moveCount==2 && lastMove.Axis==aZ && lastMove.Pos==1000 && CDecapping_Step==CDecapping_Move_PrevR);
    }
    /* HOME: Z 원점 확정 뒤 Body를 먼저 풀고, 열림 확인 또는 최소 시간 뒤에만 Y 전진 */
    prepare();sPhase=DFSM_HOME;xSL.isBusy=1;xSL.isHomed=0;SET_STARTED(SUB_HOMEZ);HomingSeq.Step=CDECAP_HOMING_Y_HOME;
    outputs=(1u<<AIR_CT_BODY_GRIP_PIN);gTriggerCount=6000;frame();
    CHECK("HOME releases the Body before any Y output",
          !(outputs&(1u<<AIR_CT_BODY_GRIP_PIN)) && (outputs&(1u<<AIR_CT_BODY_UNGRIP_PIN)) && (outputs&3u)==0 &&
          HomingSeq.Step==CDECAP_HOMING_BODY_RELEASE);
    gTriggerCount+=EXPECT_BODY_TICKS;frame();
    CHECK("HOME Y Forward waits for the Body opening",(outputs&3u)==0);
    xSL.CDecapping_Sensor.CT_Body_Grip_Detect_Open=1;frame();
    CHECK("HOME Body release completion starts the extra settle wait",
          (outputs&3u)==0 && HomingSeq.Step==CDECAP_HOMING_BODY_RELEASE_SETTLE);
    gTriggerCount+=EXPECT_SETTLE_TICKS-1;frame();
    CHECK("HOME Y Forward waits the extra 2 s after the Body release",(outputs&3u)==0);
    gTriggerCount++;frame();
    CHECK("HOME Y Forward starts 2 s after the Body release completes",
          (outputs&(1u<<Y_PIN_F_CONTROLLER)) && !(outputs&(1u<<Y_PIN_B_CONTROLLER)) && HomingSeq.Step==CDECAP_HOMING_Y_WAIT);
    /* HOME 시작: Cap만 풀고 Body는 잡은 채로 Z 탐색에 들어간다(2026-11-25) */
    prepare();sPhase=DFSM_HOME;xSL.isBusy=1;xSL.isHomed=0;CLR_STARTED(SUB_HOMEZ);HomingSeq.Step=CDECAP_HOMING_NONE;
    outputs=(1u<<AIR_CT_BODY_GRIP_PIN)|(1u<<AIR_CT_CAP_GRIP_PIN);gTriggerCount=7000;frame();
    CHECK("HOME start releases the Cap but keeps the Body gripped",
          (outputs&(1u<<AIR_CT_BODY_GRIP_PIN)) && !(outputs&(1u<<AIR_CT_BODY_UNGRIP_PIN)) &&
          !(outputs&(1u<<AIR_CT_CAP_GRIP_PIN)) && (outputs&(1u<<AIR_CT_CAP_UNGRIP_PIN)) &&
          (outputs&3u)==0 && HomingSeq.Step==CDECAP_HOMING_GRIP_RELEASE);
    gTriggerCount+=EXPECT_HOME_CAP_TICKS-1;frame();
    CHECK("HOME Z search waits for the Cap release time",HomingSeq.Step==CDECAP_HOMING_GRIP_RELEASE && homeMoves==0);
    gTriggerCount++;frame();
    CHECK("HOME Z search begins with the Body still gripped",
          HomingSeq.Step==CDECAP_HOMING_H_SEARCH && (outputs&(1u<<AIR_CT_BODY_GRIP_PIN)) && (outputs&3u)==0);
    /* ORG: Z 0 복귀 → Body 해제(오류 후 잡힌 채 남은 경우) → 열림 확인 또는 최소 시간 → Y 전진 */
    prepare();position[aZ]=-50000;outputs=(1u<<AIR_CT_BODY_GRIP_PIN);gTriggerCount=3000;
    CDecap_Action_Statemachine(ACTION_ORIGIN);
    CHECK("ORG first returns Z to 0 without touching Body or Y",
          moveCount==1 && lastMove.Axis==aZ && lastMove.Pos==0 && (outputs&(1u<<AIR_CT_BODY_GRIP_PIN)) && (outputs&3u)==0);
    position[aZ]=0;frame();
    CHECK("ORG releases the Body after Z arrives, before any Y output",
          !(outputs&(1u<<AIR_CT_BODY_GRIP_PIN)) && (outputs&(1u<<AIR_CT_BODY_UNGRIP_PIN)) && (outputs&3u)==0);
    gTriggerCount+=EXPECT_BODY_TICKS;frame();
    CHECK("ORG Y Forward waits for the Body opening",(outputs&3u)==0);
    xSL.CDecapping_Sensor.CT_Body_Grip_Detect_Open=1;frame();
    CHECK("ORG Body release completion starts the extra settle wait",(outputs&3u)==0 && Origin_Step==Recovery_Body_Release_Settle);
    gTriggerCount+=EXPECT_SETTLE_TICKS-1;frame();
    CHECK("ORG Y Forward waits the extra 2 s after the Body release",(outputs&3u)==0);
    gTriggerCount++;frame();
    CHECK("ORG Y Forward starts 2 s after the Body release completes",(outputs&(1u<<Y_PIN_F_CONTROLLER)) && !(outputs&(1u<<Y_PIN_B_CONTROLLER)));
    xSL.CDecapping_Sensor.Y_F_Limit_Sensor=0;xSL.CDecapping_Sensor.Y_B_Limit_Sensor=1;frame();frame();frame();
    CHECK("ORG completes at Y Forward with the Body released",
          CDecap_GetPhase()==DFSM_IDLE && CDecap_GetOperationResult()==2 && !xSL.isError && (outputs&3u)==0);
    prepare();position[aZ]=0;gTriggerCount=4000;CDecap_Action_Statemachine(ACTION_ORIGIN);frame();
    xSL.CDecapping_Sensor.CT_Body_Grip_Detect_Open=1;frame();
    CHECK("ORG with the Body already open still waits the extra 2 s",(outputs&3u)==0 && Origin_Step==Recovery_Body_Release_Settle);
    gTriggerCount+=EXPECT_SETTLE_TICKS;frame();
    CHECK("ORG with the Body already open moves Y after the extra 2 s",(outputs&(1u<<Y_PIN_F_CONTROLLER)) && !xSL.isError);
    return failures?1:0;
}
'''
with tempfile.TemporaryDirectory(prefix="decapper-gripper-wait-") as directory:
    source = Path(directory) / "waits.c"
    exe = source.with_suffix(".exe")
    source.write_text(code, encoding="utf-8")
    subprocess.run([os.environ["ZIG_EXE"], "cc", "-std=c11", "-Wno-format", str(source), "-o", str(exe)], check=True)
    raise SystemExit(subprocess.run([str(exe)]).returncode)
