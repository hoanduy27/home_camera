# `yolo_pose` — people and keypoints

!!! info "Status: built (M3); default model not chosen yet"
    All three detectors and both decoders are built and unit-tested with
    synthetic tensors. Which model becomes the default is decided by replay
    and live measurements (Progress).

Provides `PEOPLE`: for every person in the frame, a bounding box, a score and
the 17 COCO keypoints with per-keypoint scores, in frame pixel coordinates.

## Model and runtimes

Two model families are built in M3, and the default was chosen by
measured results ([D-019](../decisions.md#d-019)): **`rtmo_pose`**. Both
are one-stage multi-person pose models that output COCO-17 keypoints, so
both provide the same `PEOPLE` key:

| Detector | Model (licence) | Runtime | Use |
|---|---|---|---|
| `yolo_pose` | YOLO-pose, e.g. `yolo11n-pose` (AGPL-3.0 weights, user-supplied) | OpenVINO IR on Intel CPU / iGPU, no PyTorch | Alternative: about half the cost, but loses people lying partly hidden |
| `yolo_pose_ultralytics` | same | `ultralytics` + PyTorch (CPU or CUDA) | Development, export, NVIDIA hosts |
| `rtmo_pose` | RTMO from MMPose (Apache-2.0) | ONNX model run with OpenVINO (or ONNX Runtime) | **Default** ([D-019](../decisions.md#d-019)), licence-compatible with this repo |

Each model family has one private output decoder (letterbox, confidence
filter, NMS, keypoint scaling), written and tested once with synthetic
tensors.

Other runtimes or models (ONNX Runtime, RTMPose) are further detectors that
provide the same `PEOPLE` key. Plugins don't change.

```yaml
detectors:
  people:
    type: yolo_pose
    model: /models/yolo11n-pose_openvino_model   # directory with the IR (.xml + .bin)
    device: AUTO          # OpenVINO device: CPU, GPU (iGPU), AUTO
    min_score: 0.5        # person confidence
    iou: 0.45             # overlap above which duplicates are merged (NMS)
    input_size: 640       # as exported
```

| Detector | `model` | Runtime options |
|---|---|---|
| `yolo_pose` | IR folder or `.xml` file, or an `.onnx` file | `device` (`CPU`, `GPU`, `AUTO`) |
| `yolo_pose_ultralytics` | `.pt` file or a folder holding one | `device` (`cpu`, `cuda:0`) |
| `rtmo_pose` | `.onnx` file or a folder holding one | `runtime` (`openvino`, `onnxruntime`), `device` (OpenVINO only) |

All three share `min_score`, `iou` and `input_size`. A missing runtime
fails at startup, naming the extra to install. `/cameras` shows the number of
people in the latest frame and the detector's `ms_mean` / `ms_p95`.

## Decoders

| Family | Input | Output |
|---|---|---|
| YOLO-pose | letterboxed to a square, **centred**, padded grey (114); RGB scaled to 0..1; `(1, 3, S, S)` float32 | `(1, 56, N)` (or `(1, N, 56)`): `cx, cy, w, h, score` and 17 × `x, y, visibility` |
| RTMO | resized into the **top-left** corner, padded grey (114); raw BGR 0..255 (the model normalises); `(1, 3, S, S)` float32 | `dets (1, N, 5)`: `x1, y1, x2, y2, score`; `keypoints (1, N, 17, 3)`: `x, y, score` |

Both then drop people below `min_score`, merge duplicates (NMS at `iou`),
and map boxes and keypoints back to frame pixels, clipped to the frame. The
RTMO conventions match rtmlib's reference implementation (its default score
threshold is 0.7; ipcam's `min_score` defaults to 0.5).

- **No weights in the repo or the image.** The model path is configuration.
  You export it once on a dev machine
  (`yolo export model=yolo11n-pose.pt format=openvino`) and mount it into
  the container read-only.
- Runtimes are optional extras (`ipcam[openvino]`, `ipcam[ultralytics]`).
  The core image doesn't grow unless you enable one.
- **Licence.** Ultralytics code and weights are AGPL-3.0, while this
  repository is Apache-2.0 ([D-010](../decisions.md#d-010)). ipcam never
  ships either: you supply the model file, and `ultralytics` is an optional
  extra. RTMO is Apache-2.0. Supporting both satisfies both licences. The
  **default is RTMO** ([D-019](../decisions.md#d-019)), chosen from replays
  of a live staged-fall session: 5 of 5 falls with no false alarms, against
  4 of 5 for YOLO.

## Getting a model

ipcam never downloads weights and none are in the repository or the image.
You fetch or export a model once, put it in the models folder
(`IPCAM_MODELS_DIR`, default `./models`, git-ignored), and the
[pose compose override](../../deployment/index.md#pose-detection) mounts it
read-only at `/models`.

**YOLO-pose → OpenVINO IR** (`yolo_pose`). Run this on any machine, in a
throwaway environment, not ipcam's. Ultralytics downloads the AGPL-3.0
weights `yolo11n-pose.pt` on first use:

```sh
python3 -m venv /tmp/yolo-export && . /tmp/yolo-export/bin/activate
pip install ultralytics openvino
yolo export model=yolo11n-pose.pt format=openvino imgsz=640
mkdir -p models && mv yolo11n-pose_openvino_model models/
```

```yaml
people: {type: yolo_pose, model: /models/yolo11n-pose_openvino_model}
```

For `yolo_pose_ultralytics`, copy `yolo11n-pose.pt` into the models folder
and install the extra (`uv sync --extra ultralytics`, or build the image with
`EXTRAS=ultralytics`).

**RTMO → ONNX** (`rtmo_pose`, Apache-2.0). OpenMMLab publishes ONNX exports
(the same files rtmlib uses). `rtmo-s` is the small model, and `rtmo-m` and `rtmo-l`
are larger. All take 640 × 640 inputs:

```sh
mkdir -p models/rtmo-s && cd models/rtmo-s
curl -LO https://download.openmmlab.com/mmpose/v1/projects/rtmo/onnx_sdk/rtmo-s_8xb32-600e_body7-640x640-dac2bf74_20231211.zip
unzip rtmo-s_8xb32-600e_body7-640x640-dac2bf74_20231211.zip
ls      # end2end.onnx, deploy.json, detail.json, pipeline.json (unpacked flat)
```

| Size | Archive |
|---|---|
| `rtmo-m` | `https://download.openmmlab.com/mmpose/v1/projects/rtmo/onnx_sdk/rtmo-m_16xb16-600e_body7-640x640-39e78cc4_20231211.zip` |
| `rtmo-l` | `https://download.openmmlab.com/mmpose/v1/projects/rtmo/onnx_sdk/rtmo-l_16xb16-600e_body7-640x640-b37118ce_20231211.zip` |

```yaml
people: {type: rtmo_pose, model: /models/rtmo-s, runtime: openvino}   # the folder with end2end.onnx
```

## Cost

At `analysis_fps: 2`, on a laptop-class Intel CPU, `yolo11n-pose` takes
~40–65 ms per frame and `rtmo-s` ~85–120 ms (OpenVINO, measured live and in
replays). Both are well inside the 500 ms budget. The cost on the target host
is measured during M3 and recorded in
[Example setup](../../deployment/example-setup.md).
