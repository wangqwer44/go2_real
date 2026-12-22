# SimpleVLN으로 Go2 실기 시험하기

외부 PC의 vLLM이 영어 지시문과 카메라 영상을 받아 다음 동작을 제안한다. `python -m go2`는 기본으로 이동 명령을 보내지 않는다. **주행은 기체와 조작기를 직접 확인할 수 있는 사람이 한 동작씩 승인한다.** 이번 준비에서 실물 보행, 정지 거리와 기체별 호환성은 검증 전이다. 이 클라이언트에는 장애물·낙하 감지 기능이 없다.

실기 통신과 한 동작 제어에는 `go2_real`의 `motion.py`, `sdk2.py`, `ros_bridge.py`를 사용한다. **SimpleVLN만 시험할 때는 LightNav 가중치를 받거나 LightNav 서버를 실행할 필요가 없다.**

## 1. 가중치와 기체 없이 점검

새 PC에서는 이 비공개 저장소에 접근 가능한 계정으로 복제한다. 아래 명령은 클라이언트와 가상 주행 테스트에 필요한 패키지만 설치한다. 이후 명령은 모두 저장소 최상위에서 실행한다.

```bash
git clone https://github.com/wangqwer44/go2_real.git
cd go2_real
python3.11 -m venv .venv
PY=.venv/bin/python
"$PY" -m pip install 'numpy>=1.26,<3' 'Pillow>=10'
"$PY" -B -m unittest -v go2.test_go2
"$PY" -B selftest.py
```

기존 복제본은 최신 `main`에서 `PY=.venv/bin/python`을 지정하고 테스트부터 실행하면 된다. 두 테스트는 로컬 모의 HTTP 서버와 가상 기체를 이용한다.

연구용 `simple_vln` 폴더에서 실행할 때는 `PY=envs/vllm/bin/python`으로 설정한다. 클라이언트가 이웃 폴더 `../go2_real`에서 제어기를 찾는다. 다른 경로에 있다면 `GO2_REAL_ROOT`로 지정한다. 이 경우 `selftest.py`, `install.sh`, `.ros/setup.bash`는 제어기 폴더에 있다.

평가를 `DUMP=1`로 끝낸 뒤에는 `"$PY" -B -m go2.audit runs/smoke_bnb4/requests`처럼 해당 실행의 요청 폴더를 넣어 본다. 서버나 기체에 연결하지 않고 거부한 응답의 파일명과 원인, 허용된 첫 동작별 개수를 출력한다. 거부된 응답이 있으면 종료 코드는 1이다. 이 검사는 저장된 문장의 형식만 확인한다.

## 2. 모델을 바꿔서 사진으로 검증

체크포인트와 GPU 서버 환경은 별도로 준비한다. 실험 서버가 실행 중이면 `curl -fsS http://127.0.0.1:22001/v1/models`로 경로와 모델 이름을 확인한다. GPU 한 장을 공유하므로 평가나 지연 시간 측정 중에는 추가 요청을 피한다.

서버가 없고 GPU를 사용할 수 있을 때만 별도 터미널에서 아래 예시를 실행한다. 실험에서 사용한 vLLM 0.18.0과 bitsandbytes가 설치된 환경에서 실행하며, `CKPT`는 실제로 준비한 모델 폴더로 바꾼다.

```bash
CKPT=/path/to/SimpleVLN_Qwen3VL_4B_RL_bf16
vllm serve "$(realpath "$CKPT")" --served-model-name qwen3vl \
  --host 127.0.0.1 --port 22001 --gpu-memory-utilization 0.60 \
  --max-model-len 4096 --max-num-seqs 8 --limit-mm-per-prompt '{"image":9}' \
  --dtype bfloat16 --quantization bitsandbytes
```

이 예시는 BF16 가중치를 띄울 때 bitsandbytes로 4비트 양자화한다. BF16으로 실행하려면 마지막 `--quantization bitsandbytes`를 뺀다. 연구용 폴더에서는 `bash scripts/serve.sh "$CKPT" bnb4` 또는 `bash scripts/serve.sh "$CKPT" bf16`을 쓸 수 있다. 최종 가중치가 정해지면 해당 모델에 맞는 서버 설정을 사용한다.

클라이언트 터미널에서 같은 체크포인트 경로와 시험할 사진을 지정한다. 연구용 폴더에 있는 예시 경로는 `checkpoints/SimpleVLN_Qwen3VL_4B_RL_bf16`과 `runs/check_habitat.png`이다. 클라이언트는 같은 PC의 서버에 연결하며 모델 이름과 포트는 `--model`, `--port`로 바꿀 수 있다.

```bash
CKPT=/path/to/SimpleVLN_Qwen3VL_4B_RL_bf16
IMAGE=/path/to/room.jpg
TASK='Go out of the room and turn left. Walk past the dining room and stop by the coffee table.'
"$PY" -B -m go2 --image "$IMAGE" --instruction "$TASK" --checkpoint "$CKPT"
```

- `root`는 서버가 보고한 가중치 경로다. `--checkpoint`를 주면 절대 경로가 일치해야 한다. 같은 파일로 BF16과 4비트를 모두 실행할 수 있어 양자화 형식은 서버 실행 로그에서 따로 확인한다.
- `answer`는 모델 출력이고 `next_step`은 한 번에 허용할 동작이다. `latency_ms`는 요청 전송부터 응답 수신까지의 시간이다. 측정에는 카메라 수신, 이미지 준비, 사람의 승인 시간이 빠져 있다.
- `--image`에 여러 장을 시간순으로 지정하면 시점마다 이전 사진을 포함해 추론한다. 재생 중에는 STOP 예측도 기록하고 다음 사진으로 넘어간다. 무효 응답은 오류로 종료한다. 이 모드에서는 기체 드라이버를 불러오지 않는다.

## 3. Go2로부터 읽기만 하기

### SDK2

Go2 EDU 유선 연결과 전방 카메라를 가정했다. [Unitree 사용자 설명서와 조작기 안내](https://www.unitree.com/app/go2/) 및 [개발 환경 설정](https://support.unitree.com/home/en/developer/Quick_start)을 확인한다. 전용망에는 대상 기체 한 대만 둔다. 새 PC에서는 저장소 최상위에서 `bash install.sh sdk2 "$PY"`를 한 번 실행한다. [통신 설정 안내](https://github.com/wangqwer44/go2_real/blob/main/README.md)의 SDK2 및 ROS 2 절을 참고한다.

```bash
ip -br address
NIC=enp4s0  # 실제 Go2 전용 유선 인터페이스 이름으로 변경
"$PY" -B -m go2 --backend sdk2 --interface "$NIC" --probe --save go2/captures/probe01
```

`--probe`는 모델 없이 카메라 한 장과 6초 동안의 위치·조작기 수신을 확인한다. `view_000000.png`에서 상하·좌우 방향, 시야와 가려진 영역을 살핀다. 입력은 640×480 중앙 자르기라서 넓은 영상은 양쪽이 잘린다. 시뮬레이션과 실기의 카메라 높이, 화각, 왜곡 차이는 별도 확인이 필요하다.

[SDK2 카메라](https://github.com/unitreerobotics/unitree_sdk2_python/blob/master/example/go2/front_camera/camera_opencv.py)와 [조작기 예제](https://github.com/unitreerobotics/unitree_sdk2_python/blob/master/example/wireless_controller/wireless_controller.py)를 참고한다. R2 단독 입력이 다른 동작을 일으키지 않는지 먼저 확인한다. 스틱을 중앙에 놓고 R2를 눌렀다 놓을 때 `keys=0 → 16 → 0`과 `enable=False → True → False`가 함께 보여야 한다. `feedback_received`는 최근 상태 수신을 뜻한다. 버튼의 실제 동작과 해제는 화면에서 확인한다.

### ROS 2 Jazzy

기존 브리지가 카메라와 상태, 조작기 입력을 발행해야 한다. 표준 메시지는 아래처럼 점검한다.

```bash
source /opt/ros/jazzy/setup.bash
/usr/bin/python3 -B -m go2 --backend ros2 --probe --save go2/captures/ros01
```

| 백엔드 | 자세 | 조작기 | 주행 시에만 발행 |
|---|---|---|---|
| `ros2` | `/odom` | `/joy` | `/cmd_vel` (Twist) |
| `unitree_ros2` | `/sportmodestate` | `/wirelesscontroller` | `/api/sport/request` (Request) |

Unitree 메시지는 `source .ros/setup.bash` 후 `--backend unitree_ros2`를 쓴다. 두 방식 모두 기본 카메라는 `/camera/image_raw`이다. 압축 영상은 `--camera /camera/image_raw/compressed --compressed`로 지정한다. 토픽은 `--state`, `--remote`, `--cmd`로 바꾼다. 표준 ROS 2 주행에는 `--probe`로 확인한 전용 물리 버튼의 인덱스를 `--enable-button`으로 지정한다. Joy 어댑터는 버튼만 확인한다. 같은 조작기의 스틱으로 주행 명령을 보내는 노드는 끈다. 해제 상태에서도 위치와 조작기 시각이 갱신되는지 확인한다. 좌표계는 연속된 미터 단위 위치, 전진 +x, 좌회전 양의 yaw를 전제한다.

## 4. 같은 장면으로 경량 모델 비교

가중치 없이 수동으로 기록할 수 있다. 기체가 정지한 시점마다 Enter를 누르고 끝나면 `q`를 입력한다. 아래 첫 명령은 주행 명령을 보내지 않는다. 두 번째 명령은 저장된 경로를 이용한다.

```bash
"$PY" -B -m go2 --backend sdk2 --interface "$NIC" --record --save go2/captures/route01
TASK='Walk straight ahead and stop before the doorway.'
"$PY" -B -m go2 --image go2/captures/route01/view_*.png --instruction "$TASK" \
  --checkpoint "$CKPT" --save go2/captures/predictions01
```

`--save`는 새 폴더를 만든다. 기존 경로를 주면 중단한다. `events.jsonl`에 예측과 지연 시간, 실행한 경우 동작 전후 자세를 남긴다. `requests/*.json`은 평가 코드처럼 `messages`와 `answer`를 담는다. 영상을 포함하므로 캡처와 요청 파일 모두 로컬에 보관한다. 비교 시 같은 사진과 지시문을 쓰고, 출력 폴더를 모델마다 다르게 지정한다. 이 재생으로 행동 차이를 비교할 수 있다. 실제 이동에 따른 경로 성공률은 별도로 측정한다.

먼저 실시간 카메라 한 장으로 정지 상태에서 예측한다.

```bash
"$PY" -B -m go2 --backend sdk2 --interface "$NIC" --instruction "$TASK" \
  --checkpoint "$CKPT" --save go2/captures/preview01
```

## 5. 기체가 움직일 수 있는 감독 시험

사람·동물·장애물·단차가 없는 평탄한 통제 구역에서만 시도한다. 기체를 안정적으로 세우고 제어 프로그램은 하나만 사용한다. 자동 기립이나 모드 변경은 수행하지 않는다. **독립적인 비상 정지와 통신 단절 시 기체 또는 브리지 자체의 정지를 확인하기 전에는 이 단계로 진행하지 않는다.** [SDK2의 Move](https://github.com/unitreerobotics/unitree_sdk2_python/blob/814556d15970dd2ecf1c9984e845ca02ab07e206/unitree_sdk2py/go2/sport/sport_client.py#L124-L132)는 응답을 기다리지 않는다. PC가 멈추거나 연결이 끊어지면 정지 명령도 도착하지 않을 수 있다.

```bash
"$PY" -B -m go2 --backend sdk2 --interface "$NIC" --instruction "$TASK" \
  --checkpoint "$CKPT" --execute --steps 1 --save go2/captures/step01
```

1. 화면의 `next_step`을 읽고 해당 방향이 비어 있는지 확인한다. 원치 않는 예측이면 승인하지 않는다.
2. 예측 후 모든 버튼을 놓았다가 허용 버튼을 새로 누르고 유지한다. 놓으면 동작 중단을 요청한다. SDK2와 Unitree ROS 2는 R2를 사용한다.
3. 정지 여부와 실제 이동 방향·거리를 확인한다. 필요할 때만 `--steps`를 늘린다. 기본 1회, 최대 12회이며 각 동작에 새 영상과 새 승인이 필요하다.

[평가 코드](https://github.com/simplevln/SimpleVLN/blob/0216a1aa2d78e5f093595265d28bd90b29e0c87e/eval/vln/eval.py)의 프롬프트와 표본 추출을 따른다. 첫 사진은 과거와 현재에 두 번 쓰고, 이후 최근 200장 중 과거 최대 8장과 현재 1장을 JPEG로 보낸다. 추론은 temperature 0, 최대 64토큰이다. 응답 전체가 정해진 형식이어야 한다. 해석 오류, 잘린 출력, 이동 후 동일 영상은 중단 사유다. `forward 75 cm, turn right 30 degree`도 전진 목표 25cm 한 번만 승인할 수 있다. 좌우 회전 목표는 15°다. STOP이면 추가 이동 없이 종료한다.

[기존 제어기](https://github.com/wangqwer44/go2_real/blob/main/motion.py)가 위치 피드백으로 이동량을 확인한다. 설정 상한은 전진 0.15m/s, 회전 0.35rad/s이고 한 동작 제한은 3.5초다. 상태나 조작기 수신이 0.25초 넘게 끊기거나 기울기가 15°를 넘으면 중단한다. 촬영부터 승인까지 6초가 지나면 새로 시도한다. SDK2 카메라는 요청 시각, 조작기는 PC 수신 시각을 쓰므로 기체가 오래된 값을 재전송하는 경우를 완전히 식별할 수 없다.
