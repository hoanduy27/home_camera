# `yolo_pose` — people and keypoints

!!! info "Status: planned (M3)"

Provides `PEOPLE`: for every person in the frame, a bounding box, a score and
the 17 COCO keypoints with per-keypoint scores, in frame pixel coordinates.

## Model and runtimes

Two model families are built in M3, so the default can be chosen by
measured results instead of up front. Both are one-stage multi-person pose
models that output COCO-17 keypoints, so both provide the same `PEOPLE` key:

| Detector | Model (licence) | Runtime | Use |
|---|---|---|---|
| `yolo_pose` | YOLO-pose, e.g. `yolo11n-pose` (AGPL-3.0 weights, user-supplied) | OpenVINO IR on Intel CPU / iGPU, no PyTorch | Candidate ([D-001](../decisions.md#d-001)) |
| `yolo_pose_ultralytics` | same | `ultralytics` + PyTorch (CPU or CUDA) | Development, export, NVIDIA hosts |
| `rtmo_pose` | RTMO from MMPose (Apache-2.0) | ONNX model run with OpenVINO (or ONNX Runtime) | Candidate, licence-compatible with this repo |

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
    input_size: 640
```

- **No weights in the repo or the image.** The model path is configuration.
  You export it once on a dev machine
  (`yolo export model=yolo11n-pose.pt format=openvino`) and mount it into
  the container read-only.
- Runtimes are optional extras (`ipcam[openvino]`, `ipcam[ultralytics]`).
  The core image doesn't grow unless you enable one.
- **Licence.** Ultralytics code and weights are AGPL-3.0, while this
  repository is Apache-2.0 ([D-010](../decisions.md#d-010)). ipcam never
  ships either: you supply the model file, and `ultralytics` is an optional
  extra. RTMO is Apache-2.0. Supporting both satisfies both licences; the
  **default is chosen in M3 from replay and live results** (accuracy on
  staged falls, false alarms, per-frame cost on the real host) and recorded as
  a decision that settles D-001.

## Cost

At `analysis_fps: 2`, a nano pose model on a laptop-class Intel CPU takes
tens of milliseconds per frame. That's well inside the 500 ms budget, but it
must be measured on the real host during M3 and recorded in
[Example setup](../../deployment/example-setup.md).
