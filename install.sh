#!/usr/bin/env bash
# Install only machine-specific code. Never connect to DDS or start a robot.
set -eo pipefail
root="$(cd "$(dirname "$0")" && pwd)"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT

checkout() {
    git init -q "$tmp/$1"
    git -C "$tmp/$1" fetch -q --depth 1 "https://github.com/$2.git" "$3"
    git -C "$tmp/$1" checkout -q --detach FETCH_HEAD
}

case "$1" in
    sdk2)
        # Use the same interpreter as the SDK2 client.
        python_bin="${2:-python3}"
        export CYCLONEDDS_HOME="$root/.sdk/dds"
        checkout cyclone eclipse-cyclonedds/cyclonedds abb064e35b6fbc79554c255ff8b371333e87b029
        checkout sdk unitreerobotics/unitree_sdk2_python 814556d15970dd2ecf1c9984e845ca02ab07e206
        cmake -S "$tmp/cyclone" -B "$tmp/build" -DCMAKE_INSTALL_PREFIX="$CYCLONEDDS_HOME" -DBUILD_TESTING=OFF
        cmake --build "$tmp/build" --target install --parallel 4
        # NumPy and Pillow are provided by the client. No OpenCV, SDK examples or DDS CLI needed.
        "$python_bin" -m pip install --no-cache-dir --no-deps --upgrade --target "$root/.sdk/python" \
            'cyclonedds==0.10.2' "$tmp/sdk"
        PYTHONPATH="$root/.sdk/python" "$python_bin" -c \
            'from unitree_sdk2py.go2.video.video_client import VideoClient
from unitree_sdk2py.go2.sport.sport_client import SportClient
import numpy, PIL'
        ;;
    ros2)
        # Build the official message definitions only, for Ubuntu 24.04 / ROS Jazzy.
        export PATH=/usr/bin:/bin
        source /opt/ros/jazzy/setup.bash
        checkout rosidl_dds ros2/rosidl_dds 8d6fdb365792c81861cf1d49da2d265e91dca86d
        checkout unitree unitreerobotics/unitree_ros2 668d1ec5a05d1c38d3306bdca7d59f2ba3581a88
        cd "$tmp"
        export CMAKE_BUILD_PARALLEL_LEVEL=2
        flags=(--install-base "$root/.ros" --cmake-args -DPython3_EXECUTABLE=/usr/bin/python3 -DBUILD_TESTING=OFF)
        colcon build --base-paths rosidl_dds --packages-select rosidl_generator_dds_idl "${flags[@]}"
        source "$root/.ros/setup.bash"
        colcon build --base-paths unitree/cyclonedds_ws/src/unitree --packages-select unitree_go unitree_api "${flags[@]}"
        source "$root/.ros/setup.bash"
        /usr/bin/python3 -c 'from unitree_go.msg import SportModeState, WirelessController
from unitree_api.msg import Request'
        ;;
    *)
        echo 'usage: bash install.sh sdk2 [path/to/python] | bash install.sh ros2' >&2
        exit 2
        ;;
esac
