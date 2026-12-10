"""
Phase 2: Video ingestion.

VideoStream wraps cv2.VideoCapture for both live webcam feeds and
uploaded video files behind one common interface. It also handles
frame skipping so that later (in Phase 3) we don't run expensive
AI inference on every single frame.

Design note: this class only handles CAPTURE + ENCODING for streaming
to the browser. Detection logic is intentionally NOT here — Phase 3
will hook into `frames()` to run models on sampled frames without
touching this module.
"""
import cv2
import time
import threading
from typing import Optional, Union

from backend.config import settings


class VideoStream:
    """
    Wraps a video source (webcam index or file path) and exposes:
      - frames(): generator yielding raw BGR numpy frames (every frame)
      - mjpeg_frames(): generator yielding JPEG-encoded bytes for HTTP streaming
      - frame_skip: only every Nth frame is marked "for processing" via
        should_process flag, so Phase 3 detection can subsample cheaply.
    """

    def __init__(self, source: Union[int, str] = 0, frame_skip: Optional[int] = None):
        """
        source: 0 (or another int) for a webcam index, or a file path
                (str) for an uploaded video.
        frame_skip: process every Nth frame for AI (doesn't affect the
                    raw display stream, only the `should_process` flag).
        """
        self.source = source
        self.frame_skip = frame_skip if frame_skip is not None else settings.FRAME_SKIP
        self._frame_count = 0
        self._lock = threading.Lock()
        self._cap = cv2.VideoCapture(source)

        if not self._cap.isOpened():
            raise RuntimeError(f"Could not open video source: {source}")

    def is_opened(self) -> bool:
        return self._cap.isOpened()

    def read(self):
        """
        Reads a single frame.
        Returns (success, frame, should_process).
        should_process is True only every `frame_skip`-th frame —
        Phase 3 will use this to decide whether to run detection.
        """
        with self._lock:
            success, frame = self._cap.read()
            if not success:
                return False, None, False

            self._frame_count += 1
            should_process = (self._frame_count % self.frame_skip == 0)
            return True, frame, should_process

    def frames(self):
        """Generator yielding (frame, should_process) tuples until the source ends."""
        while True:
            success, frame, should_process = self.read()
            if not success:
                break
            yield frame, should_process

    def mjpeg_frames(self, target_fps: Optional[float] = None):
        """
        Generator yielding JPEG-encoded frame bytes formatted as
        multipart HTTP chunks, ready for a StreamingResponse with
        media type 'multipart/x-mixed-replace; boundary=frame'.

        target_fps: if set, throttles output to roughly this rate.
        Useful for uploaded files, which would otherwise stream as
        fast as the disk can read (way faster than real playback speed).
        """
        frame_interval = (1.0 / target_fps) if target_fps else 0
        while True:
            success, frame, _ = self.read()
            if not success:
                break

            ok, buffer = cv2.imencode(".jpg", frame)
            if not ok:
                continue

            chunk = (
                b"--frame\r\n"
                b"Content-Type: image/jpeg\r\n\r\n" + buffer.tobytes() + b"\r\n"
            )
            yield chunk

            if frame_interval:
                time.sleep(frame_interval)

    def release(self):
        with self._lock:
            self._cap.release()

    def __del__(self):
        try:
            self.release()
        except Exception:
            pass


class MonitoredSource:
    """Single-reader broadcast video source with built-in detection.

    One daemon thread owns the ``cv2.VideoCapture``. Every captured frame is
    optionally run through the detector pipeline once, JPEG-encoded once, and
    broadcast to every subscriber — so multiple viewers share the same frames
    and the same inference workload instead of competing for ``read()`` calls
    or duplicating inference. Detection keeps running with zero subscribers,
    which is what makes unattended camera monitoring work.
    """

    def __init__(
        self,
        source: Union[int, str],
        source_label: str,
        detector_manager=None,
        event_manager=None,
        frame_skip: Optional[int] = None,
        target_fps: Optional[float] = None,
        reconnect_attempts: int = 3,
        reconnect_delay: float = 2.0,
    ):
        self.source = source
        self.source_label = source_label
        self._detector_manager = detector_manager
        self._event_manager = event_manager
        self._frame_skip = frame_skip
        self._target_fps = target_fps
        self._reconnect_attempts = reconnect_attempts
        self._reconnect_delay = reconnect_delay
        self._stop = threading.Event()
        self._cond = threading.Condition()
        self._latest_chunk: Optional[bytes] = None
        self._seq = 0
        self._thread: Optional[threading.Thread] = None
        self.alive = False
        self.last_error: Optional[str] = None

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self.alive = True
        self._thread = threading.Thread(
            target=self._run,
            daemon=True,
            name=f"monitor-{self.source_label}",
        )
        self._thread.start()

    def _run(self) -> None:
        stream: Optional[VideoStream] = None
        failures = 0
        frame_interval = (1.0 / self._target_fps) if self._target_fps else 0.0
        try:
            while not self._stop.is_set():
                if stream is None or not stream.is_opened():
                    try:
                        stream = VideoStream(
                            source=self.source, frame_skip=self._frame_skip
                        )
                    except RuntimeError as exc:
                        self.last_error = str(exc)
                        failures += 1
                        if failures > self._reconnect_attempts:
                            break
                        self._stop.wait(self._reconnect_delay)
                        continue
                    failures = 0

                success, frame, should_process = stream.read()
                if not success:
                    stream.release()
                    stream = None
                    self.last_error = "frame read failed"
                    failures += 1
                    if failures > self._reconnect_attempts:
                        break
                    self._stop.wait(self._reconnect_delay)
                    continue
                failures = 0

                if should_process and self._detector_manager is not None:
                    try:
                        detections = self._detector_manager.detect_all(frame)
                        if detections and self._event_manager is not None:
                            frame = self._detector_manager.draw_all(frame, detections)
                            self._event_manager.process_detections(
                                frame,
                                detections,
                                source=self.source_label,
                                annotated_frame=frame,
                            )
                    except Exception as exc:
                        # Detection failure must not terminate the stream.
                        print(
                            f"[Detection] Failed to process "
                            f"{self.source_label}: {exc}"
                        )

                ok, buffer = cv2.imencode(".jpg", frame)
                if ok:
                    chunk = (
                        b"--frame\r\nContent-Type: image/jpeg\r\n\r\n"
                        + buffer.tobytes() + b"\r\n"
                    )
                    with self._cond:
                        self._latest_chunk = chunk
                        self._seq += 1
                        self._cond.notify_all()
                if frame_interval:
                    self._stop.wait(frame_interval)
        finally:
            if stream is not None:
                stream.release()
            self.alive = False
            with self._cond:
                self._cond.notify_all()

    def subscribe(self):
        """Yield MJPEG chunks as produced; one copy per subscriber.

        Terminates when the worker stops. Subscribing is cheap — frames are
        encoded once by the worker, not per client.
        """
        seen = 0
        while True:
            with self._cond:
                while (
                    self._seq == seen
                    and self.alive
                    and not self._stop.is_set()
                ):
                    self._cond.wait(timeout=30)
                if self._seq == seen:
                    # Worker stopped and no new frame arrived.
                    return
                chunk = self._latest_chunk
                seen = self._seq
            if chunk is not None:
                yield chunk

    def stop(self) -> None:
        self._stop.set()
        with self._cond:
            self._cond.notify_all()


class WebcamManager:
    """On-demand monitored webcam shared by all dashboard viewers."""

    _worker: Optional[MonitoredSource] = None
    _lock = threading.Lock()
    _clients = 0

    @classmethod
    def get_stream(
        cls,
        source: Union[int, str] = 0,
        detector_manager=None,
        event_manager=None,
    ) -> MonitoredSource:
        with cls._lock:
            if cls._worker is None or not cls._worker.alive:
                cls._worker = MonitoredSource(
                    source=source,
                    source_label="webcam",
                    detector_manager=detector_manager,
                    event_manager=event_manager,
                )
                try:
                    cls._worker.start()
                except RuntimeError:
                    cls._worker = None
                    raise
                cls._clients = 0
            cls._clients += 1
            return cls._worker

    @classmethod
    def release_client(cls, worker: Optional[MonitoredSource] = None):
        """Release one HTTP client and stop the webcam when none remain."""
        with cls._lock:
            if cls._worker is None or (
                worker is not None and worker is not cls._worker
            ):
                return
            cls._clients = max(0, cls._clients - 1)
            if cls._clients == 0:
                cls._worker.stop()
                cls._worker = None

    @classmethod
    def release(cls):
        """Force-stop the shared webcam worker."""
        with cls._lock:
            if cls._worker is not None:
                cls._worker.stop()
                cls._worker = None
            cls._clients = 0


def resolve_source(source_str: str):
    """Convert numeric camera source strings to webcam indexes."""

    return int(source_str) if source_str.isdigit() else source_str


class CameraStreamManager:
    """Manage continuously monitored camera workers keyed by camera id.

    Workers keep running with zero viewers so detection is independent of
    whether anyone is watching the feed.
    """

    _workers: dict[int, MonitoredSource] = {}
    _lock = threading.Lock()

    @classmethod
    def get_worker(
        cls,
        camera_id: int,
        source,
        source_label: Optional[str] = None,
        detector_manager=None,
        event_manager=None,
    ) -> MonitoredSource:
        """Return (starting if necessary) the monitored worker for a camera."""

        with cls._lock:
            worker = cls._workers.get(camera_id)
            if worker is None or not worker.alive:
                worker = MonitoredSource(
                    source=source,
                    source_label=source_label or f"camera:{camera_id}",
                    detector_manager=detector_manager,
                    event_manager=event_manager,
                    target_fps=25,
                )
                cls._workers[camera_id] = worker
                worker.start()
            return worker

    @classmethod
    def is_running(cls, camera_id: int) -> bool:
        with cls._lock:
            worker = cls._workers.get(camera_id)
            return bool(worker and worker.alive)

    @classmethod
    def release(cls, camera_id: int) -> None:
        """Stop and drop a camera worker (disable/delete paths)."""

        with cls._lock:
            worker = cls._workers.pop(camera_id, None)
        if worker is not None:
            worker.stop()

    @classmethod
    def stop_all(cls) -> None:
        """Stop every camera worker (application shutdown)."""

        with cls._lock:
            workers = list(cls._workers.values())
            cls._workers.clear()
        for worker in workers:
            worker.stop()
