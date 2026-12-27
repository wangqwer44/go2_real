# Go2에서 LightNav M2_mix 사용하기

`M2_mix/step_021740`은 `F_d3_sig/last`가 만든 10개 행동의 특징에 직전 동작과 기억 상태를 결합한다. 이 패키지의 기본 설정은 기존 `F_d3_sig`다. 새 모델은 서버와 클라이언트 양쪽에서 `--model m2_mix`로 선택한다.

**실물 Go2 주행은 검증 전이다.** 이전 Isaac Sim 시연 5회에서 모델이 스스로 멈춘 경우가 1회, 스텝 한도에 도달한 경우가 1회, 기체가 넘어진 경우가 3회 있었다. 시연마다 스텝 한도가 달랐다. 아래 예제는 사진 한 장으로 예측만 확인한다.

## 파일과 환경

[설치 안내](../README.md)의 Python 3.11 환경을 사용한다. `go2_real/`에서 아래 명령을 실행한다.

- 기본 모델 파일은 `runtime/model/model.safetensors`다. 기존 설치본을 그대로 사용할 수 있다. 새 폴더에서 `bash download_model.sh`를 실행하면 GitHub 릴리스에서 기본 모델을 받는다.
- 추가 파일은 `m2_mix/memory.safetensors`(15,306,160바이트)다. 아래 명령으로 [M2_mix 릴리스](https://github.com/wangqwer44/go2_real/releases/tag/model-m2-mix-v1)에서 이 파일을 자동으로 받는다. 학습 상태 파일과 학습 코드는 필요 없다.
- 기존 기본 모델, 추가 모듈, 설정 파일은 모두 아래 검사를 통과해야 한다. 서버가 시작될 때도 같은 검사를 한다.

```bash
bash download_model.sh m2_mix
sha256sum --check m2_mix/sha256sums.txt
.venv/bin/python selftest.py
```

## 오프라인 추론

첫 터미널에서 서버를 실행한다. CPU로 확인하려면 `--device cpu`를 쓴다.

```bash
.venv/bin/python serve.py --model m2_mix --device cuda --port 8767
```

두 번째 터미널에서 상태와 사진 추론을 확인한다. 상태에는 `ckpt`가 `M2_mix/step_021740`, `params`가 `520913932`, `memory.loops`가 2로 표시된다.

```bash
curl -fsS http://127.0.0.1:8767/health
.venv/bin/python run.py --model m2_mix --port 8767 \
  --image /path/to/room.jpg --instruction "Walk forward and stop at the door."
```

기본 모델로 돌아갈 때는 서버와 클라이언트 모두에서 `--model m2_mix`를 빼고 서버를 다시 시작한다. 기본 포트는 8765다. 다른 모델의 서버에 연결하면 요청이 거부된다.

## 기억 상태와 동작

- 한 서버는 한 번에 한 주행을 처리한다. 새 실행의 첫 사진에서 기억을 초기화한다. `--image`를 여러 번 실행하면 매번 처음부터 시작한다.
- 연속 판단에서는 최근에 완료한 한 동작과 누적 이력에서 고른 최대 8장, 각 영상의 상대 위치를 쓴다. 예를 들어 `forward 75`를 제안해도 기존 Go2 제어기가 전진 25cm를 완료하면 다음 입력은 `forward 25`다.
- 주행 ID, 지시문, 스텝 순서, 완료 동작이 어긋나면 요청을 거부한다. 정지 선택과 마지막 스텝에서 기억을 지운다. 주행 중 서버를 재시작한 경우 처음부터 다시 시작한다.
- [기존 Go2 클라이언트](../README.md)의 SDK2와 ROS 2 미리보기 명령에도 같은 모델 옵션과 포트를 사용한다. 모델 선택은 기체 제어 권한이나 조작기 승인 조건에 영향을 주지 않는다.
