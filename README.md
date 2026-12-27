# Go2 실기용 LightNav와 SimpleVLN

**SimpleVLN 가중치를 시험하려면 [SimpleVLN 실행 안내](go2/README.md)를 따른다.** `python -m go2`가 외부 PC의 vLLM에 연결한다. LightNav 가중치 다운로드는 건너뛴다. 두 모델은 같은 SDK2·ROS 2 통신 코드와 한 동작씩 승인하는 제어기를 사용한다.

## LightNav

외부 PC에서 Go2의 카메라 영상과 영어 지시문으로 다음 행동을 결정한다. 기본 모델은 `F_d3_sig/last`다. 이전 동작과 기억 상태를 함께 쓰려면 [M2_mix 실행 방법](m2_mix/README.md)을 따른다. 첫 연결에는 **Go2 EDU 유선 LAN과 SDK2**를 권장한다. ROS 2는 사용하는 브리지에 맞춰 두 방식 중 하나를 선택한다.

**현재 검증 범위**는 CPU와 GPU 추론, SDK2의 로컬 모의 카메라·상태 수신, ROS 2의 격리된 테스트 토픽, 가상 주행이다. 실제 Go2에서 보행, 정지 거리, 센서 방향과 펌웨어 호환성은 확인 전이다. 이 프로그램에는 충돌·낙하 방지 기능이 없다.

## 1. 실험실 PC에서 준비하기

Ubuntu와 Python 3.11을 기준으로 한다. 이 저장소에 추론 코드와 토크나이저, 모델 설정이 들어 있다. 원본 연구 저장소와 학습 데이터는 필요 없다. **가중치 약 2GB는 [기본 모델 릴리스](https://github.com/wangqwer44/go2_real/releases/tag/model-f-d3-sig-v1)에서 한 번 내려받는다.**

Git과 curl을 설치한다. GitHub 로그인 없이 복제와 가중치 다운로드가 가능하다.

```bash
git clone https://github.com/wangqwer44/go2_real.git ~/go2_real
cd ~/go2_real
bash download_model.sh
python3.11 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python selftest.py
```

M2_mix를 사용하려면 `bash download_model.sh m2_mix`를 실행한다. 기본 모델이 이미 있으면 SHA-256을 확인하고 [기억 모듈 약 15MB](https://github.com/wangqwer44/go2_real/releases/tag/model-m2-mix-v1)만 추가로 받는다.

GitHub 웹에서 기본 모델을 직접 내려받을 경우 `model.safetensors`를 `runtime/model/`에 넣고 `bash download_model.sh`로 SHA-256을 확인한다. 이 스크립트는 기존 파일을 덮어쓰지 않는다. 기기에 맞는 torch 2.7.1과 torchvision 0.22.1을 따로 설치할 경우 requirements 설치 전에 같은 가상환경에 설치한다.

**터미널 A**에서 모델 서버를 시작한다. GPU를 사용할 때는 `--device cpu`를 `--device cuda`로 바꾼다.

```bash
cd ~/go2_real
OMP_NUM_THREADS=5 .venv/bin/python serve.py --device cpu
```

**터미널 B**에서 서버 상태를 확인한다. `params=517088002`, `pose=true`를 확인한 뒤 2절에서 연결 방식을 고른다. 모든 클라이언트는 같은 PC의 `127.0.0.1`에 연결한다. 포트를 변경하려면 양쪽에 같은 `--port`를 지정한다.

```bash
cd ~/go2_real
curl -fsS http://127.0.0.1:8765/health
```

사진으로 먼저 시험하려면 `.venv/bin/python run.py --image /path/to/room.jpg --instruction "Walk forward and stop at the door."`에서 사진 경로를 바꿔 실행한다. 이 명령은 기체에 연결하지 않는다.

## 2. Go2에 연결하고 정지 상태에서 확인하기

모델 서버 없이도 `--probe`로 카메라와 6초간의 상태·버튼 입력을 확인할 수 있다. `--instruction`만 주면 예측 1회를 출력한다. 두 경우 모두 이동 명령을 발행하지 않는다. `--save captures`는 모델이 보는 정사각형 RGB 입력을 저장한다. 같은 경로에서 재실행하면 이전 파일을 덮어쓴다.

### A. SDK2와 Go2 EDU

최초 1회 `bash install.sh sdk2 .venv/bin/python`을 실행한다. Git, CMake, C/C++ 빌드 도구가 필요하다. [Unitree Python SDK2](https://github.com/unitreerobotics/unitree_sdk2_python)와 Cyclone DDS를 이 폴더의 `.sdk/`에 설치한다.

[Unitree 네트워크 설정 문서](https://support.unitree.com/home/en/developer/Quick_start)에 따라 Go2 전용 유선망을 준비한다. LAN에 대상 로봇 한 대만 두고 실제 연결된 NIC 이름을 확인한다. 아래의 `enp4s0`은 예시다. 실험실 PC의 실제 유선 인터페이스로 바꾼다.

```bash
ip -br address
NIC=enp4s0
.venv/bin/python run.py --backend sdk2 --interface "$NIC" --probe --save captures
.venv/bin/python run.py --backend sdk2 --interface "$NIC" \
  --instruction "Walk forward and stop at the door."
```

[SDK2 전방 카메라 예제](https://github.com/unitreerobotics/unitree_sdk2_python/blob/master/example/go2/front_camera/camera_opencv.py)의 `GetImageSample()`과 [Go2 상태 토픽](https://github.com/unitreerobotics/unitree_sdk2/blob/main/include/unitree/dds_wrapper/robots/go2/go2_pub.h)인 `rt/sportmodestate`, `rt/wirelesscontroller`를 사용한다. 리모컨 스틱을 중앙에 두고 다른 버튼을 모두 놓은 상태에서 [R2 비트](https://github.com/unitreerobotics/unitree_sdk2_python/blob/master/example/wireless_controller/wireless_controller.py)가 `keys=0 → 16 → 0`으로 바뀌는지 확인한다. 기체에서 R2에 별도 동작이 배정된 경우 이 구성을 사용하지 않는다.

### B. ROS 2 브리지

시스템 Python에 NumPy와 Pillow가 필요하다. 브리지가 이미 카메라와 위치, 조작기 토픽을 공급해야 한다. 이 폴더의 ROS 클라이언트는 기존 브리지에 연결된다. 터미널 B에서 시스템 Python을 사용한다. 두 방식 모두 기본 영상은 `/camera/image_raw`의 `sensor_msgs/msg/Image`다. `rgb8`, `bgr8`, `rgba8`, `bgra8`을 받는다. 압축 영상은 `--camera /camera/image_raw/compressed --compressed`처럼 지정한다.

| 선택 | 위치와 자세 | 조작기 | 이동 명령 |
|---|---|---|---|
| `ros2` | `/odom` · nav_msgs/Odometry | `/joy` · sensor_msgs/Joy | `/cmd_vel` · geometry_msgs/Twist |
| `unitree_ros2` | `/sportmodestate` · unitree_go/SportModeState | `/wirelesscontroller` · unitree_go/WirelessController | `/api/sport/request` · unitree_api/Request |

```bash
source /opt/ros/jazzy/setup.bash
ros2 topic list -t
/usr/bin/python3 run.py --backend ros2 --probe --save captures
/usr/bin/python3 run.py --backend ros2 --enable-button 4 --instruction "Turn left at the door."
```

표준 브리지는 `--probe`의 `buttons=[...]`로 안전하게 사용할 물리 버튼의 배열 인덱스를 먼저 확인한다. `4`는 예시다. 버튼을 놓거나 누르고 있을 때 모두 `/joy`가 새 시각으로 계속 발행되어야 한다. 자세는 미터 단위의 연속적인 로컬 좌표계, 전진은 기체 +x, 좌회전은 양의 yaw를 전제로 한다. 프레임이 갑자기 바뀌는 지도 좌표는 피한다.

Ubuntu 24.04의 ROS 2 Jazzy에서 `unitree_go`, `unitree_api`가 없다면 ROS 2 개발 환경과 colcon을 준비하고 `bash install.sh ros2`를 한 번 실행한다. 이미 별도 작업공간에 설치했다면 아래의 `source .ros/setup.bash` 대신 해당 작업공간의 설정을 불러온다.

공식 [unitree_ros2](https://github.com/unitreerobotics/unitree_ros2) 메시지를 쓴다면 아래 구성을 사용한다. 기체에 직접 DDS로 연결할 때에는 해당 로봇의 Cyclone DDS 미들웨어와 NIC 설정이 선행돼야 한다. `.ros/`는 메시지 정의만 제공한다. RGB 토픽은 별도로 공급한다.

```bash
source /opt/ros/jazzy/setup.bash
source .ros/setup.bash
ros2 topic list -t
/usr/bin/python3 run.py --backend unitree_ros2 --probe --save captures
/usr/bin/python3 run.py --backend unitree_ros2 --instruction "Walk straight ahead."
```

토픽 이름은 `--camera`, `--state`, `--remote`, `--cmd`로 바꾼다. 예를 들어 저주파 기체 상태는 `--state /lf/sportmodestate`로 선택한다. 공식 인터페이스의 명령은 [요청 형식](https://github.com/unitreerobotics/unitree_ros2/blob/master/example/src/src/common/ros2_sport_client.cpp)과 [API 번호](https://github.com/unitreerobotics/unitree_ros2/blob/master/example/src/include/common/ros2_sport_client.h)에 맞춰 Move 1008, StopMove 1003을 사용한다.

## 3. 감독하에 한 동작 시험하기

- 평평하고 비어 있는 통제 구역에서 사람, 동물, 장애물, 계단과 충분한 거리를 확보한다. 로봇은 조작자가 먼저 안정적으로 세운다. 자동 기립이나 모드 전환은 수행하지 않는다.
- 독립적인 비상 정지 수단과 통신 단절 시 로봇 또는 브리지 자체의 정지 동작을 먼저 확인한다. [SDK2 Move](https://github.com/unitreerobotics/unitree_sdk2_python/blob/master/unitree_sdk2py/go2/sport/sport_client.py)는 응답을 기다리지 않는다. PC 정지, 네트워크 단절, 프로세스 강제 종료 시 소프트웨어 정지 명령은 도착하지 않을 수 있다.
- 제어 클라이언트는 하나만 실행한다. 다른 자율주행 노드, 키보드 제어기, 같은 조작기를 쓰는 원격 조종 노드의 동시 송신을 막는다. 영상 방향, 위치 변화, 조작기 해제 신호를 확인한다. 이상이 있으면 미리보기까지만 진행한다.

아래 명령은 실제 기체를 움직일 수 있다. SDK2를 쓰는 경우 터미널 B에서 실행한다.

```bash
.venv/bin/python run.py --backend sdk2 --interface "$NIC" --execute --steps 1 \
  --instruction "Walk forward and stop at the door."
```

ROS 2는 앞에서 확인한 미리보기 명령에 `--execute --steps 1`을 추가한다. 표준 브리지는 확인한 `--enable-button`이 필요하다. 예측 후 콘솔의 `Next permitted motion`을 읽고 경로가 안전할 때만 모든 버튼을 놓았다가 허용 버튼을 새로 누르고 유지한다. SDK2와 공식 ROS 2는 R2를 쓴다. 버튼을 놓으면 해당 동작을 중단한다. 정지 후 다음 동작마다 다시 승인한다. 예상과 다르면 즉시 조작을 중단하고 기체의 정지를 확인한다.

| 항목 | 적용한 값 |
|---|---|
| 1회 목표 | 전진 25cm 또는 좌우 15°. STOP이면 종료 |
| 한 번 실행할 때의 상한 | 기본 1회, `--steps`로 최대 12회 |
| 명령 제한 | 전진 0.15m/s, 회전 0.35rad/s, 횡이동 0 |
| 갱신·중단 조건 | 20Hz 제어, 상태·조작기 수신 공백 0.25초, 관측 후 승인 기한 6초, 한 동작 3.5초 |
| 추가 중단 조건 | 15° 초과 기울기, 상태 오류, 역방향·경로 이탈, 정체, 위치 급변, 이동 전후 동일 영상 |

`forward 75`를 선택해도 전진 목표는 25cm다. 정지 후 새 영상을 받아 다시 추론한다. 이동 이력에는 실제 자세 피드백으로 완료를 확인한 동작만 기록한다. 모델에는 학습 때와 같이 완료 동작으로 계산한 상대 위치와 최대 8장의 영상을 넣는다. 512×512 중앙 자르기로 영상 양옆 일부가 제외되므로 `captures/view_000.png`를 확인한다. 목표 거리와 각도는 실제 이동 오차를 포함할 수 있다.

상태 시각이 0이거나 멈추면 주행을 거부한다. `missing/stale`이면 토픽, 시간 정보와 갱신 주기를 먼저 확인한다. SDK2 원격 입력에는 별도 시각이 없어 수신 시각을 사용한다. 펌웨어가 버튼 상태를 계속 재전송하는 상황은 이 검사로 식별할 수 없다.

## 4. 파일 구성

- `runtime/lightnav`, `runtime/laya`, `runtime/model`에 추론용 소스와 모델 파일이 있다. Laya v0.4.31의 Apache 2.0 라이선스는 [runtime/laya/LICENSE](runtime/laya/LICENSE)에 있다.
- `m2_mix/`에는 선택 모델의 추론 코드와 설정, 검사할 파일의 SHA-256 목록이 있다. 두 모델 모두 `runtime/model/model.safetensors`를 사용한다.
- `serve.py`가 추론을 담당한다. `run.py`는 SDK2와 ROS 2에서 공통으로 쓰는 클라이언트다. 기체별로 생성하는 `.sdk/`, `.ros/`, `.venv/`와 실험 사진 `captures/`는 Git에서 제외한다.
- `prepare.py`는 원본 프로젝트 관리자가 이웃 폴더 `../light_nav/`의 체크포인트를 새로 내보낼 때 사용하는 스크립트다. 실험실 PC에서는 실행할 필요가 없다.
