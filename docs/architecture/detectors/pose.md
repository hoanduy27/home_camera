# `yolo_pose` — people and keypoints

!!! info "Status: planned (M3)"

Provides `PEOPLE`: for every person in the frame, a bounding box, a score and
the 17 COCO keypoints with per-keypoint scores, in frame pixel coordinates.

## Model and runtimes

The model is **YOLO-pose** (e.g. `yolo11n-pose`). Two detectors share one
private output decoder (letterbox, confidence filter, NMS, keypoint scaling),
so the decoding is written and tested once:

| Detector | Runtime | Use |
|---|---|---|
| `yolo_pose` | OpenVINO IR on Intel CPU / iGPU, ~100 MB, no PyTorch | Production ([D-001](../decisions.md#d-001)) |
| `yolo_pose_ultralytics` | `ultralytics` + PyTorch (CPU or CUDA), GBs on disk | Development, export, NVIDIA hosts |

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
- **Licence.** Ultralytics code and weights are AGPL-3.0, while this repository
  is Apache-2.0 ([D-010](../decisions.md#d-010)). ipcam never ships either:
  the user supplies the model file, and `ultralytics` is an optional extra.
  Choosing the default model for M3 is an open question in
  [Progress](../../progress/index.md#open-questions).

## Cost

At `analysis_fps: 2`, a nano pose model on a laptop-class Intel CPU takes
tens of milliseconds per frame. That's well inside the 500 ms budget, but it
must be measured on the real host during M3 and recorded in
[Example setup](../../deployment/example-setup.md).
