"""Shared process-wide EventManager for every detection pipeline.

Both the HTTP streaming routes and the background camera workers funnel
confirmed detections through this single manager so debouncing, screenshots,
persistence, and notifications stay consistent across sources.
"""
from backend.events.event_manager import EventManager

shared_event_manager = EventManager()
