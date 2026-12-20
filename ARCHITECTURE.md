# CakeCam Architecture

**English** · [Русский](ARCHITECTURE_RU.md)

## Overview

CakeCam watches a robot fight through an overhead camera. When the robots
move into a corner, CakeCam can ask OBS to show a close-up of that corner.
The overhead feed stays active, so CakeCam can still see when the robots
move away.

Two parts of the application use the same feed differently. The director
needs the **most recent frame** to decide which camera to show. The recorder
needs **frames in capture order** to preserve the timing of the fight.
Capture sends frames down both paths independently.

```mermaid
flowchart TD
    Input["DirectShow camera or video file"] --> Capture
    subgraph Main["CakeCam process"]
        Capture["Capture thread"] -->|Latest frame and sequence ID| UI["GUI thread"]
        Capture -->|Bounded frame queue| Recorder["Recording thread"]
        UI -->|Raw boxes by sequence ID| Recorder
        UI -->|Filtered counts per zone| Director["Director on GUI thread"]
        Director -->|Desired camera ID| UI
        UI -->|Latest scene request| Client["OBS client thread"]
    end
    UI -->|Shared frame and control queue| Worker["Detector process"]
    Worker -->|Result queue| UI
    Recorder --> Files["MKV and JSONL parts"]
    Client <-->|WebSocket v5| OBS["OBS Studio"]
```

For installation, model selection and OBS setup, see the [README](README.md).

## Components

| File | Responsibility |
| --- | --- |
| [main.py](main.py) | Initializes multiprocessing and starts the application. |
| [app.py](cakecam/app.py) | Coordinates capture, detection, recording and scene selection. |
| [camera.py](cakecam/camera.py) | Reads DirectShow cameras and plays video files. |
| [detector.py](cakecam/detector.py) | Exchanges frames with the detector process and runs inference. |
| [arena.py](cakecam/arena.py) | Stores the arena outline and computes its bounding rectangle. |
| [zones.py](cakecam/zones.py) | Manages trigger polygons, geometry, priority and edit history. |
| [director.py](cakecam/director.py) | Selects a camera from zone counts and timing rules. |
| [obs.py](cakecam/obs.py) | Reads and changes the OBS program scene over WebSocket. |
| [recorder.py](cakecam/recorder.py) | Encodes video and matches detections to recorded frames. |
| [video_view.py](cakecam/video_view.py) | Draws the preview, overlays and playback controls. |
| [config.py](cakecam/config.py) | Loads, migrates and saves application settings. |

## The main loop

The GUI runs on the main thread. On each refresh, it does five things.

1. Read the latest frame and its sequence number from the capture thread.
2. Update the arena and zone coordinates for the current resolution, then
   submit the frame and detector settings.
3. Collect completed detections. Send raw boxes to the recorder and count
   boxes above the user's confidence threshold in each zone.
4. Update the director. If **Auto switch** is enabled, send the selected
   camera ID to the OBS client as a scene name.
5. Draw the preview, controls and status bar using the latest available state.

A refresh can receive zero, one or several detection results. The preview
uses the newest result. The director and recorder receive each new batch.
Drawing the same frame twice therefore adds no extra samples to a zone's average.

## Concurrency

### Camera thread

Opening a DirectShow camera can take seconds. A disconnected device can
also leave a read waiting on the driver. One thread owns the device so the
GUI can keep responding while the driver works.

After five consecutive failed reads or reads taking over 500 ms, CakeCam
reopens the camera. Failed open attempts increase the retry delay from
100 ms to a maximum of 5 seconds.

For video files, the same thread schedules frames by presentation time.
Dragging the seek bar replaces the pending seek request, so the decoder
can go straight to the latest requested position.

### Detector process

Inference runs in a separate Python process with its own interpreter lock.
This keeps the GUI and model from competing for the same Python execution
time. The worker loads the inference libraries only when needed.

If the worker exits unexpectedly, the GUI reports the failure in the
status bar. The capture thread can continue supplying frames to the recorder.

### Recording thread

Capture feeds a queue that holds up to **60 frames**. The recording thread
takes frames in order and encodes them independently of the preview.

If the encoder falls behind and the queue fills, capture drops incoming
recording frames. The UI counts these drops separately from frames
intentionally skipped by **Max FPS**.

### OBS thread

The GUI stores one desired scene. The OBS thread handles authentication,
network requests and reconnection. If the desired shot changes while OBS
is offline, only the latest choice matters when the connection returns.

## Detection

### Shared memory

The GUI and detector share one frame buffer. A sequence number identifies
the frame currently in it.

1. The GUI writes the pixels and sequence number under a lock.
2. The worker copies the newest frame under the same lock.
3. The worker releases the lock before running inference.

While the worker processes frame 100, capture might reach frame 104.
The next inference can start at 104, skipping 101–103. This prevents
old frames from accumulating ahead of a live camera decision.

Two queues carry smaller messages. The control queue delivers settings,
shared memory references and the stop command. The result queue carries
detections, frame IDs, backend status and inference FPS.

### Inference backends

| Model | Backend in Auto mode | Edition |
| --- | --- | --- |
| `.onnx` | OpenVINO on CPU | CPU Only and Full |
| `.pt` | Ultralytics on GPU with CPU fallback | Full |

Changing the model path, backend or input size reloads the model.
Changing the confidence threshold takes effect on the returned boxes
without loading the model again.

### Arena masking

The worker blacks out pixels outside the arena's bounding rectangle
on its private frame copy. The image dimensions stay the same, so
detection coordinates map directly onto the preview and trigger zones.
The recorder receives the original image without masks or overlays.

## Camera switching

### Trigger zones

Each zone is a polygon linked to a camera ID. A detection counts when
its box center lies inside the polygon. A robot in an overlap can count
toward both zones.

The director averages counts over each zone's **Enter time**, with a
minimum window of 0.2 seconds. It waits for a full window before allowing
the first cut.

For example, a zone with **Robots** set to **1.5** receives four samples
over a full window.

| Sample | 1 | 2 | 3 | 4 | Mean |
| --- | --- | --- | --- | --- | --- |
| Robots detected | 2 | 1 | 2 | 2 | **1.75** |

The zone still qualifies after one missed detection. A mean of exactly
1.5 would fail because the comparison is strictly greater than the threshold.

### Switching rules

1. **Priority.** The first qualifying zone in the list wins. Moving a zone
   up the list changes its priority and preserves its detection history.
2. **Min hold.** The current shot must stay on air for its minimum duration.
   The main camera has its own hold time.
3. **Exit time.** If no zone qualifies, the active zone's exit timer starts.
   Returning to the main camera requires both the exit delay and the hold
   time to have elapsed. A cut to another qualifying zone needs only the hold.
4. **Return to main.** When disabled, the director keeps the current zone
   until another zone qualifies.

The [director tests](tests/test_director.py) cover overlapping decisions,
brief detection gaps and changes in priority.

## Recording

### Video encoding

The recorder tries HEVC NVENC, H.264 NVENC and software x264 in that order.
It starts a new MKV part when the configured duration expires or the frame
dimensions change.

Presentation timestamps follow capture time. If a frame drops, the gap
remains in the timeline. Each part starts its own millisecond clock.

### Detection metadata

Each MKV part has a matching JSONL file. The first line describes the part.
Each subsequent line describes one recorded frame. The recorder joins
detections by `seq` and stores the playback position as `pts_ms`.

| Value of `boxes` | Meaning |
| --- | --- |
| `[[x1, y1, x2, y2, confidence, label], ...]` | Detections before the UI confidence filter. |
| `[]` | The detector processed the frame and returned no boxes. |
| `null` | No matching result was available when the recorder wrote the row. |

The recorder can wait up to about one second for late results. Once a
newer sequence arrives, it can mark earlier missing results as `null`.
This distinction matters when reviewing a missed cut.

## OBS integration

Camera ID `2` maps to the OBS scene `AICam_2`. The client uses WebSocket v5
and checks the program scene once per second to detect manual changes.

- If the requested scene is already live, the client skips the cut.
- If a scene is missing, the client refreshes the scene list until it
  appears or the director chooses another shot.
- If the connection drops, the client retries after two seconds.

With automatic switching enabled, CakeCam can switch back after a manual
cut. Disable **Auto switch** to give the operator control.

## Configuration

[Settings](cakecam/settings.py), the [video list](cakecam/sources.py),
the arena and trigger zones share `config.ini`. Editors work in frame
pixels. The file stores points as fractions of the frame dimensions,
so changing resolution preserves the relative layout.

A complete drag creates one undo step. CakeCam saves committed geometry
immediately. On exit, it saves settings, stops accepting frames and waits
for the recorder to finish writing queued video and metadata.

## Known limitations

- **Arena shape.** The detector can still see areas inside the bounding
  rectangle but outside a concave arena outline.
- **Robot identity.** The director counts detections independently on each
  frame. It cannot tell whether the same robot stayed in a zone.
- **Timing.** The director timestamps results when the GUI collects them.
  Several delayed results can share a timestamp. For frame-level analysis,
  use the recording's `pts_ms`.
- **OBS state.** The director's selected camera can differ from the actual
  program scene while OBS is disconnected or a scene is missing.
