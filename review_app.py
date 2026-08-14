#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""LVBench 标注检查工具。

只使用 Python 标准库。启动后在浏览器中打开检查界面：
  python review_app.py
"""

from __future__ import annotations

import json
import mimetypes
import os
import re
import sys
import threading
import traceback
import webbrowser
from datetime import datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

ROOT = Path(__file__).resolve().parent
ORIGINAL_JSON = ROOT / "LVBench.json"
REVIEWED_JSON = ROOT / "LVBench_reviewed.json"
PROGRESS_JSON = ROOT / "review_progress.json"
LOG_DIR = ROOT / "logs"
HUMAN_LOG = LOG_DIR / "review.log"
JSONL_LOG = LOG_DIR / "changes.jsonl"
VIDEO_DIR = ROOT / "LVBench" / "videos"
WEB_DIR = ROOT / "web"
PORT = 8765

MIME_MAP = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".ico": "image/x-icon",
    ".mp4": "video/mp4",
    ".webm": "video/webm",
}


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def now_log() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


def atomic_write_json(path: Path, obj: Any) -> None:
    atomic_write_text(path, json.dumps(obj, ensure_ascii=False, indent=2) + "\n")


def parse_timestamp(value: str | None) -> float:
    """Parse MM:SS or HH:MM:SS (optional fractional seconds) into seconds."""
    if value is None:
        raise ValueError("时间为空")
    text = str(value).strip()
    if not text:
        raise ValueError("时间为空")
    parts = text.split(":")
    if len(parts) not in (2, 3):
        raise ValueError(f"无法解析时间: {value}")
    try:
        nums = [float(p) for p in parts]
    except ValueError as exc:
        raise ValueError(f"无法解析时间: {value}") from exc
    if any(n < 0 for n in nums):
        raise ValueError(f"时间为负数: {value}")
    if len(nums) == 2:
        minutes, seconds = nums
        return minutes * 60.0 + seconds
    hours, minutes, seconds = nums
    return hours * 3600.0 + minutes * 60.0 + seconds


def format_timestamp(seconds: float, prefer_hours: bool = False) -> str:
    if seconds < 0:
        seconds = 0.0
    total = int(round(seconds))
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours > 0 or prefer_hours:
        return f"{hours:02d}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


def format_duration(seconds: float) -> str:
    if seconds < 0:
        seconds = 0.0
    total = int(round(seconds))
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours > 0:
        return f"{hours:02d}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


def recompute_evidence_span(intervals: list[dict[str, Any]]) -> str:
    if not intervals:
        return "00:00"
    starts = [parse_timestamp(it.get("start_time")) for it in intervals]
    ends = [parse_timestamp(it.get("end_time")) for it in intervals]
    return format_duration(max(ends) - min(starts))


def video_path_for(video_id: str) -> Path:
    return VIDEO_DIR / f"{video_id}.mp4"


class ReviewStore:
    def __init__(self) -> None:
        self.original: list[dict[str, Any]] = []
        self.items: list[dict[str, Any]] = []
        self.by_id: dict[str, dict[str, Any]] = {}
        self.order: list[str] = []
        self.progress: dict[str, Any] = {}
        self.lock = threading.RLock()
        self.load()

    def load(self) -> None:
        if not ORIGINAL_JSON.exists():
            raise FileNotFoundError(f"找不到原始标注文件: {ORIGINAL_JSON}")

        self.original = json.loads(ORIGINAL_JSON.read_text(encoding="utf-8"))
        if not isinstance(self.original, list):
            raise ValueError("LVBench.json 必须是 JSON 数组")

        if REVIEWED_JSON.exists():
            self.items = json.loads(REVIEWED_JSON.read_text(encoding="utf-8"))
        else:
            self.items = json.loads(json.dumps(self.original, ensure_ascii=False))
            atomic_write_json(REVIEWED_JSON, self.items)

        if PROGRESS_JSON.exists():
            self.progress = json.loads(PROGRESS_JSON.read_text(encoding="utf-8"))
        else:
            self.progress = {}

        self.progress.setdefault("processed", {})
        self.progress.setdefault("interval_status", {})
        self.progress.setdefault("deleted_items", {})
        self.progress.setdefault("order", [item["qa_id"] for item in self.original])
        self.progress.setdefault("last_qa_id", None)
        self.progress.setdefault("last_interval_index", 0)

        self.order = list(self.progress["order"])
        self.by_id = {item["qa_id"]: item for item in self.items}
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        for qa_id in self.order:
            self._ensure_interval_status(qa_id)

        # 已删除的条目不应再出现在工作副本里
        for qa_id, rec in self.progress["processed"].items():
            if rec.get("status") == "deleted" and qa_id in self.by_id:
                self.progress["deleted_items"].setdefault(qa_id, self.by_id[qa_id])
                self.items = [it for it in self.items if it["qa_id"] != qa_id]
                self.by_id.pop(qa_id, None)
                self._save_reviewed_unlocked()

        self._save_progress_unlocked()

    def _save_reviewed_unlocked(self) -> None:
        atomic_write_json(REVIEWED_JSON, self.items)

    def _save_progress_unlocked(self) -> None:
        atomic_write_json(PROGRESS_JSON, self.progress)

    def _append_logs(self, action: str, payload: dict[str, Any], human: str) -> None:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        line = f"[{now_log()}] {human}\n"
        with HUMAN_LOG.open("a", encoding="utf-8") as fh:
            fh.write(line)
        record = {"ts": now_iso(), "action": action, **payload}
        with JSONL_LOG.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")

    def _item_of(self, qa_id: str) -> dict[str, Any] | None:
        return self.by_id.get(qa_id) or self.progress["deleted_items"].get(qa_id)

    def _interval_count(self, qa_id: str) -> int:
        item = self._item_of(qa_id)
        if item is None:
            return 0
        return len(item.get("evidence_intervals") or [])

    def _legacy_qa_status(self, qa_id: str) -> str:
        rec = self.progress["processed"].get(qa_id)
        if not rec:
            return "pending"
        return rec.get("status") or "pending"

    def _ensure_interval_status(self, qa_id: str) -> list[str]:
        n = self._interval_count(qa_id)
        table = self.progress.setdefault("interval_status", {})
        arr = table.get(qa_id)
        legacy = self._legacy_qa_status(qa_id)
        if arr is None:
            fill = legacy if legacy in {"passed", "modified", "deleted"} else "pending"
            arr = [fill] * n
            table[qa_id] = arr
        if len(arr) < n:
            arr.extend(["pending"] * (n - len(arr)))
        elif len(arr) > n:
            del arr[n:]
        return arr

    def _interval_status(self, qa_id: str, index: int) -> str:
        arr = self._ensure_interval_status(qa_id)
        if index < 0 or index >= len(arr):
            return "pending"
        return arr[index] or "pending"

    def _set_interval_status(self, qa_id: str, index: int, status: str) -> None:
        arr = self._ensure_interval_status(qa_id)
        if index < 0 or index >= len(arr):
            return
        arr[index] = status
        self._refresh_qa_status(qa_id)

    def _refresh_qa_status(self, qa_id: str) -> None:
        arr = self._ensure_interval_status(qa_id)
        if not arr:
            return
        if all(s == "deleted" for s in arr):
            derived = "deleted"
        elif any(s == "pending" for s in arr):
            derived = "pending"
        elif any(s == "modified" for s in arr):
            derived = "modified"
        else:
            derived = "passed"
        if derived == "pending":
            rec = self.progress["processed"].get(qa_id)
            if rec and rec.get("status") != "deleted":
                self.progress["processed"].pop(qa_id, None)
            return
        rec = self.progress.setdefault("processed", {}).setdefault(qa_id, {})
        rec["status"] = derived
        rec["updated_at"] = now_iso()

    def _status_of(self, qa_id: str) -> str:
        arr = self._ensure_interval_status(qa_id)
        if arr and all(s == "deleted" for s in arr):
            return "deleted"
        if any(s == "pending" for s in arr):
            return "pending"
        if any(s == "modified" for s in arr):
            return "modified"
        if arr and all(s == "passed" for s in arr):
            return "passed"
        return self._legacy_qa_status(qa_id)

    def _cursors(self) -> list[tuple[str, int]]:
        out: list[tuple[str, int]] = []
        for qa_id in self.order:
            for i in range(self._interval_count(qa_id)):
                out.append((qa_id, i))
        return out

    def _counts(self) -> dict[str, int]:
        counts = {
            "total": 0,
            "pending": 0,
            "passed": 0,
            "modified": 0,
            "deleted": 0,
            "qa_total": len(self.order),
        }
        for qa_id, index in self._cursors():
            status = self._interval_status(qa_id, index)
            if status not in counts:
                status = "pending"
            counts[status] += 1
            counts["total"] += 1
        counts["done"] = counts["passed"] + counts["modified"] + counts["deleted"]
        return counts

    def _list_segments(self) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        seq = 0
        for qa_id, index in self._cursors():
            item = self._item_of(qa_id)
            ev = ((item or {}).get("evidence_intervals") or [None])[index] if item else None
            if ev is None:
                ev = {}
            seq += 1
            rows.append(
                {
                    "seq": seq,
                    "qa_id": qa_id,
                    "interval_index": index,
                    "video_id": (item or {}).get("video_id", ""),
                    "start_time": ev.get("start_time", ""),
                    "end_time": ev.get("end_time", ""),
                    "description": ev.get("description", ""),
                    "question": (item or {}).get("question", ""),
                    "n_intervals": self._interval_count(qa_id),
                    "status": self._interval_status(qa_id, index),
                    "missing": item is None,
                }
            )
        return rows

    def _decorate_item(self, item: dict[str, Any], interval_index: int = 0) -> dict[str, Any]:
        qa_id = item["qa_id"]
        video_id = item.get("video_id", "")
        path = video_path_for(video_id)
        statuses = self._ensure_interval_status(qa_id)
        intervals = []
        for i, ev in enumerate(item.get("evidence_intervals") or []):
            start = ev.get("start_time")
            end = ev.get("end_time")
            try:
                start_sec = parse_timestamp(start)
                end_sec = parse_timestamp(end)
            except ValueError:
                start_sec = 0.0
                end_sec = 0.0
            intervals.append(
                {
                    **ev,
                    "start_sec": start_sec,
                    "end_sec": end_sec,
                    "duration_sec": max(0.0, end_sec - start_sec),
                    "status": statuses[i] if i < len(statuses) else "pending",
                }
            )
        if intervals:
            interval_index = max(0, min(interval_index, len(intervals) - 1))
        else:
            interval_index = 0
        idx = self.order.index(qa_id) if qa_id in self.order else -1
        return {
            "item": item,
            "intervals": intervals,
            "status": self._interval_status(qa_id, interval_index) if intervals else self._status_of(qa_id),
            "qa_status": self._status_of(qa_id),
            "interval_index": interval_index,
            "index": idx,
            "video_id": video_id,
            "video_exists": path.exists(),
            "video_url": f"/video/{video_id}.mp4" if video_id else "",
            "processed_meta": self.progress["processed"].get(qa_id),
        }

    def first_pending_cursor(self) -> tuple[str | None, int]:
        for qa_id, index in self._cursors():
            if self._interval_status(qa_id, index) == "pending":
                return qa_id, index
        return None, 0

    def neighbor_cursor(self, qa_id: str, index: int) -> tuple[tuple[str, int] | None, tuple[str, int] | None]:
        cursors = self._cursors()
        try:
            pos = cursors.index((qa_id, index))
        except ValueError:
            return None, None
        prev_c = cursors[pos - 1] if pos > 0 else None
        next_c = cursors[pos + 1] if pos + 1 < len(cursors) else None
        return prev_c, next_c

    def next_pending_cursor(self, qa_id: str | None, index: int) -> tuple[str | None, int]:
        cursors = self._cursors()
        start = 0
        if qa_id is not None:
            try:
                start = cursors.index((qa_id, index)) + 1
            except ValueError:
                start = 0
        for qa, iv in cursors[start:] + cursors[:start]:
            if self._interval_status(qa, iv) == "pending":
                return qa, iv
        return None, 0

    def first_pending_id(self) -> str | None:
        qa_id, _ = self.first_pending_cursor()
        return qa_id

    def next_pending_id(self, qa_id: str | None) -> str | None:
        nxt, _ = self.next_pending_cursor(qa_id, 0)
        return nxt

    def _payload_for(self, qa_id: str, interval_index: int = 0) -> dict[str, Any]:
        raw = self._item_of(qa_id)
        if raw is None:
            raise KeyError(qa_id)
        n = self._interval_count(qa_id)
        if n:
            interval_index = max(0, min(interval_index, n - 1))
        else:
            interval_index = 0
        prev_c, next_c = self.neighbor_cursor(qa_id, interval_index)
        next_pending = self.next_pending_cursor(qa_id, interval_index)
        first_pending = self.first_pending_cursor()
        self.progress["last_qa_id"] = qa_id
        self.progress["last_interval_index"] = interval_index
        self._save_progress_unlocked()
        return {
            "current": self._decorate_item(raw, interval_index),
            "current_qa_id": qa_id,
            "current_interval_index": interval_index,
            "prev_qa_id": prev_c[0] if prev_c else None,
            "prev_interval_index": prev_c[1] if prev_c else None,
            "next_qa_id": next_c[0] if next_c else None,
            "next_interval_index": next_c[1] if next_c else None,
            "next_pending_qa_id": next_pending[0],
            "next_pending_interval_index": next_pending[1],
            "first_pending_qa_id": first_pending[0],
            "first_pending_interval_index": first_pending[1],
            "counts": self._counts(),
        }

    def state(self, current_id: str | None = None, interval_index: int | None = None) -> dict[str, Any]:
        with self.lock:
            if current_id and current_id in self.order:
                qa_id = current_id
                iv = 0 if interval_index is None else interval_index
            else:
                qa_id, iv = self.first_pending_cursor()
                if qa_id is None and self.order:
                    qa_id = self.progress.get("last_qa_id") or self.order[0]
                    iv = int(self.progress.get("last_interval_index") or 0)
            data = {
                "items": self._list_segments(),
                "log_files": {
                    "human": str(HUMAN_LOG),
                    "jsonl": str(JSONL_LOG),
                    "reviewed": str(REVIEWED_JSON),
                    "progress": str(PROGRESS_JSON),
                },
            }
            if qa_id:
                data.update(self._payload_for(qa_id, iv))
            else:
                data.update(
                    {
                        "current": None,
                        "current_qa_id": None,
                        "current_interval_index": 0,
                        "counts": self._counts(),
                    }
                )
            return data

    def get_item(self, qa_id: str, interval_index: int = 0) -> dict[str, Any]:
        with self.lock:
            return self._payload_for(qa_id, interval_index)

    def mark_passed(self, qa_id: str, interval_index: int = 0) -> dict[str, Any]:
        with self.lock:
            if qa_id not in self.by_id:
                raise KeyError(qa_id)
            existing = self._interval_status(qa_id, interval_index)
            status = "modified" if existing == "modified" else "passed"
            self._set_interval_status(qa_id, interval_index, status)
            self.progress["last_qa_id"] = qa_id
            self.progress["last_interval_index"] = interval_index
            self._save_progress_unlocked()
            item = self.by_id[qa_id]
            evs = item.get("evidence_intervals") or []
            ev = evs[interval_index] if 0 <= interval_index < len(evs) else {}
            self._append_logs(
                "pass" if status == "passed" else "pass_after_modify",
                {
                    "qa_id": qa_id,
                    "video_id": item.get("video_id"),
                    "interval_index": interval_index,
                    "start_time": ev.get("start_time"),
                    "end_time": ev.get("end_time"),
                    "status": status,
                },
                (
                    f"通过  qa_id={qa_id}  video={item.get('video_id')}  "
                    f"区间#{interval_index}  {ev.get('start_time')}–{ev.get('end_time')}  status={status}"
                ),
            )
            return self._after_action(qa_id, interval_index)

    def modify_interval(
        self,
        qa_id: str,
        interval_index: int,
        start_time: str,
        end_time: str,
    ) -> dict[str, Any]:
        with self.lock:
            item = self.by_id.get(qa_id)
            if item is None:
                raise KeyError(qa_id)
            intervals = item.get("evidence_intervals") or []
            if interval_index < 0 or interval_index >= len(intervals):
                raise IndexError(f"区间索引越界: {interval_index}")

            start_sec = parse_timestamp(start_time)
            end_sec = parse_timestamp(end_time)
            if end_sec <= start_sec:
                raise ValueError("end_time 必须大于 start_time")

            ev = intervals[interval_index]
            old = {
                "start_time": ev.get("start_time"),
                "end_time": ev.get("end_time"),
                "video_start_time": ev.get("video_start_time"),
                "video_end_time": ev.get("video_end_time"),
            }
            prefer_hours_start = (old.get("start_time") or "").count(":") == 2 or start_sec >= 3600
            prefer_hours_end = (old.get("end_time") or "").count(":") == 2 or end_sec >= 3600
            new_start = format_timestamp(start_sec, prefer_hours_start)
            new_end = format_timestamp(end_sec, prefer_hours_end)

            ev["start_time"] = new_start
            ev["end_time"] = new_end
            if "video_start_time" in ev:
                ev["video_start_time"] = new_start
            if "video_end_time" in ev:
                ev["video_end_time"] = new_end

            item["evidence_span"] = recompute_evidence_span(intervals)
            self._save_reviewed_unlocked()

            self._set_interval_status(qa_id, interval_index, "modified")
            self.progress["last_qa_id"] = qa_id
            self.progress["last_interval_index"] = interval_index
            rec = self.progress.setdefault("processed", {}).setdefault(qa_id, {})
            rec["last_change"] = {
                "interval_index": interval_index,
                "old": old,
                "new": {"start_time": new_start, "end_time": new_end},
            }
            self._save_progress_unlocked()

            self._append_logs(
                "modify",
                {
                    "qa_id": qa_id,
                    "video_id": item.get("video_id"),
                    "interval_index": interval_index,
                    "description": ev.get("description"),
                    "old": old,
                    "new": {"start_time": new_start, "end_time": new_end},
                    "evidence_span": item.get("evidence_span"),
                },
                (
                    f"修改  qa_id={qa_id}  video={item.get('video_id')}  "
                    f"区间#{interval_index}  start {old.get('start_time')}→{new_start}  "
                    f"end {old.get('end_time')}→{new_end}  "
                    f"desc={ev.get('description')}"
                ),
            )
            return self.get_item(qa_id, interval_index)

    def delete_item(self, qa_id: str) -> dict[str, Any]:
        with self.lock:
            item = self.by_id.get(qa_id)
            if item is None:
                raise KeyError(qa_id)
            snapshot = json.loads(json.dumps(item, ensure_ascii=False))
            self.progress["deleted_items"][qa_id] = snapshot
            self.items = [it for it in self.items if it["qa_id"] != qa_id]
            self.by_id.pop(qa_id, None)
            self._save_reviewed_unlocked()
            n = len(snapshot.get("evidence_intervals") or [])
            self.progress.setdefault("interval_status", {})[qa_id] = ["deleted"] * n
            self.progress["processed"][qa_id] = {
                "status": "deleted",
                "updated_at": now_iso(),
            }
            self.progress["last_qa_id"] = qa_id
            self._save_progress_unlocked()
            self._append_logs(
                "delete",
                {
                    "qa_id": qa_id,
                    "video_id": snapshot.get("video_id"),
                    "question": snapshot.get("question"),
                    "item": snapshot,
                },
                (
                    f"删除  qa_id={qa_id}  video={snapshot.get('video_id')}  "
                    f"question={snapshot.get('question')}"
                ),
            )
            return self._after_action(qa_id, 0)

    def delete_interval(self, qa_id: str, interval_index: int) -> dict[str, Any]:
        with self.lock:
            item = self.by_id.get(qa_id)
            if item is None:
                raise KeyError(qa_id)
            intervals = item.get("evidence_intervals") or []
            if interval_index < 0 or interval_index >= len(intervals):
                raise IndexError(f"区间索引越界: {interval_index}")
            if len(intervals) <= 1:
                return self.delete_item(qa_id)

            removed = intervals.pop(interval_index)
            item["evidence_span"] = recompute_evidence_span(intervals)
            statuses = self._ensure_interval_status(qa_id)
            if 0 <= interval_index < len(statuses):
                statuses.pop(interval_index)
            self._refresh_qa_status(qa_id)
            self._save_reviewed_unlocked()
            rec = self.progress.setdefault("processed", {}).setdefault(qa_id, {})
            rec["last_change"] = {"removed_interval": removed, "interval_index": interval_index}
            self.progress["last_qa_id"] = qa_id
            self._save_progress_unlocked()
            self._append_logs(
                "delete_interval",
                {
                    "qa_id": qa_id,
                    "video_id": item.get("video_id"),
                    "interval_index": interval_index,
                    "removed": removed,
                },
                (
                    f"删除区间  qa_id={qa_id}  video={item.get('video_id')}  "
                    f"区间#{interval_index}  {removed.get('start_time')}–{removed.get('end_time')}  "
                    f"desc={removed.get('description')}"
                ),
            )
            stay = min(interval_index, max(0, len(intervals) - 1))
            nxt_qa, nxt_iv = self.next_pending_cursor(qa_id, max(stay - 1, 0))
            if nxt_qa:
                return {
                    "moved_to": nxt_qa,
                    "moved_to_interval": nxt_iv,
                    **self.get_item(nxt_qa, nxt_iv),
                }
            return self.get_item(qa_id, stay)

    def restore_item(self, qa_id: str) -> dict[str, Any]:
        with self.lock:
            snapshot = self.progress["deleted_items"].get(qa_id)
            if snapshot is None:
                raise KeyError(qa_id)
            if qa_id in self.by_id:
                raise ValueError("该条目已存在，无需恢复")
            insert_at = len(self.items)
            if qa_id in self.order:
                # 尽量插回原始相对位置
                target_pos = self.order.index(qa_id)
                existing_pos = {it["qa_id"]: i for i, it in enumerate(self.items)}
                insert_at = 0
                for oid in self.order[:target_pos]:
                    if oid in existing_pos:
                        insert_at = existing_pos[oid] + 1
            self.items.insert(insert_at, snapshot)
            self.by_id[qa_id] = snapshot
            self.progress["deleted_items"].pop(qa_id, None)
            self.progress["processed"].pop(qa_id, None)
            n = len(snapshot.get("evidence_intervals") or [])
            self.progress.setdefault("interval_status", {})[qa_id] = ["pending"] * n
            self.progress["last_qa_id"] = qa_id
            self.progress["last_interval_index"] = 0
            self._save_reviewed_unlocked()
            self._save_progress_unlocked()
            self._append_logs(
                "restore",
                {"qa_id": qa_id, "video_id": snapshot.get("video_id")},
                f"恢复  qa_id={qa_id}  video={snapshot.get('video_id')}",
            )
            return self.get_item(qa_id, 0)

    def _after_action(self, qa_id: str, interval_index: int = 0) -> dict[str, Any]:
        nxt_qa, nxt_iv = self.next_pending_cursor(qa_id, interval_index)
        if nxt_qa:
            return {
                "moved_to": nxt_qa,
                "moved_to_interval": nxt_iv,
                **self.get_item(nxt_qa, nxt_iv),
                "counts": self._counts(),
            }
        if qa_id in self.by_id or qa_id in self.progress["deleted_items"]:
            data = self.get_item(qa_id, interval_index)
        else:
            data = {"current": None, "current_qa_id": None, "current_interval_index": 0}
        data["moved_to"] = data.get("current_qa_id")
        data["moved_to_interval"] = data.get("current_interval_index", 0)
        data["counts"] = self._counts()
        data["all_done"] = self.first_pending_cursor()[0] is None
        return data


STORE: ReviewStore | None = None


def get_store() -> ReviewStore:
    global STORE
    if STORE is None:
        STORE = ReviewStore()
    return STORE


class ReviewHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt: str, *args: Any) -> None:
        sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

    def handle(self) -> None:
        try:
            super().handle()
        except (ConnectionAbortedError, ConnectionResetError, BrokenPipeError, TimeoutError):
            pass

    def handle_one_request(self) -> None:
        try:
            super().handle_one_request()
        except (ConnectionAbortedError, ConnectionResetError, BrokenPipeError, TimeoutError):
            self.close_connection = True

    def _send(self, status: int, body: bytes, content_type: str, extra: dict[str, str] | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        if extra:
            for key, value in extra.items():
                self.send_header(key, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _send_json(self, obj: Any, status: int = 200) -> None:
        raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self._send(status, raw, "application/json; charset=utf-8")

    def _read_json(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            return {}
        raw = self.rfile.read(length)
        if not raw:
            return {}
        data = json.loads(raw.decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError("请求体必须是 JSON 对象")
        return data

    def do_HEAD(self) -> None:
        self.do_GET(head_only=True)

    def do_GET(self, head_only: bool = False) -> None:
        parsed = urlparse(self.path)
        path = unquote(parsed.path)
        try:
            if path in ("/", "/index.html"):
                return self._serve_file(WEB_DIR / "index.html", head_only=head_only)
            if path.startswith("/static/"):
                rel = path[len("/static/") :]
                return self._serve_file((WEB_DIR / rel).resolve(), allowed_root=WEB_DIR, head_only=head_only)
            if path.startswith("/video/"):
                return self._serve_video(path, head_only=head_only)
            if path == "/api/state":
                qs = parse_qs(parsed.query)
                current = (qs.get("qa_id") or [None])[0]
                interval_raw = (qs.get("interval") or [None])[0]
                interval_idx = int(interval_raw) if interval_raw not in (None, "") else None
                return self._send_json(get_store().state(current, interval_idx))
            if path.startswith("/api/item/"):
                qa_id = unquote(path[len("/api/item/") :])
                qs = parse_qs(parsed.query)
                interval_raw = (qs.get("interval") or ["0"])[0]
                return self._send_json(get_store().get_item(qa_id, int(interval_raw or 0)))
            if path == "/favicon.ico":
                self.send_response(204)
                self.end_headers()
                return
            self._send_json({"error": "not found", "path": path}, 404)
        except KeyError:
            self._send_json({"error": "条目不存在"}, 404)
        except Exception as exc:
            traceback.print_exc()
            self._send_json({"error": str(exc)}, 500)

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        path = unquote(parsed.path)
        try:
            payload = self._read_json()
            store = get_store()
            if path == "/api/pass":
                return self._send_json(
                    store.mark_passed(payload["qa_id"], int(payload.get("interval_index") or 0))
                )
            if path == "/api/modify":
                return self._send_json(
                    store.modify_interval(
                        payload["qa_id"],
                        int(payload["interval_index"]),
                        str(payload["start_time"]),
                        str(payload["end_time"]),
                    )
                )
            if path == "/api/delete":
                return self._send_json(store.delete_item(payload["qa_id"]))
            if path == "/api/delete_interval":
                return self._send_json(
                    store.delete_interval(payload["qa_id"], int(payload["interval_index"]))
                )
            if path == "/api/restore":
                return self._send_json(store.restore_item(payload["qa_id"]))
            self._send_json({"error": "not found", "path": path}, 404)
        except KeyError as exc:
            self._send_json({"error": f"条目不存在: {exc}"}, 404)
        except (ValueError, IndexError) as exc:
            self._send_json({"error": str(exc)}, 400)
        except Exception as exc:
            traceback.print_exc()
            self._send_json({"error": str(exc)}, 500)

    def _serve_file(
        self,
        path: Path,
        allowed_root: Path | None = None,
        head_only: bool = False,
    ) -> None:
        path = path.resolve()
        root = (allowed_root or WEB_DIR).resolve()
        if root not in path.parents and path != root:
            self._send_json({"error": "forbidden"}, 403)
            return
        if not path.is_file():
            self._send_json({"error": "not found"}, 404)
            return
        content_type = MIME_MAP.get(path.suffix.lower()) or mimetypes.guess_type(str(path))[0] or "application/octet-stream"
        data = path.read_bytes()
        extra = {"Cache-Control": "no-cache"}
        if head_only:
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            for key, value in extra.items():
                self.send_header(key, value)
            self.end_headers()
            return
        self._send(200, data, content_type, extra)

    def _serve_video(self, path: str, head_only: bool = False) -> None:
        name = unquote(path[len("/video/") :])
        if name.lower().endswith(".mp4"):
            video_id = name[:-4]
        else:
            video_id = name
        # 防止路径穿越
        if "/" in video_id or "\\" in video_id or ".." in video_id:
            self._send_json({"error": "invalid video id"}, 400)
            return
        file_path = video_path_for(video_id)
        if not file_path.is_file():
            self._send_json({"error": f"找不到视频: {video_id}.mp4"}, 404)
            return

        file_size = file_path.stat().st_size
        range_header = self.headers.get("Range")
        start = 0
        end = file_size - 1
        status = 200
        if range_header:
            match = re.match(r"bytes=(\d*)-(\d*)", range_header.strip())
            if not match:
                self.send_error(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
                return
            if match.group(1):
                start = int(match.group(1))
            if match.group(2):
                end = int(match.group(2))
            if start >= file_size or end < start:
                self.send_response(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
                self.send_header("Content-Range", f"bytes */{file_size}")
                self.end_headers()
                return
            end = min(end, file_size - 1)
            status = 206

        length = end - start + 1
        self.send_response(status)
        self.send_header("Content-Type", "video/mp4")
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(length))
        self.send_header("Cache-Control", "public, max-age=86400")
        if status == 206:
            self.send_header("Content-Range", f"bytes {start}-{end}/{file_size}")
        self.end_headers()
        if head_only:
            return
        try:
            with file_path.open("rb") as fh:
                fh.seek(start)
                remaining = length
                while remaining > 0:
                    chunk = fh.read(min(1024 * 1024, remaining))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    remaining -= len(chunk)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            return


def main() -> None:
    os.chdir(ROOT)
    try:
        get_store()
    except Exception as exc:
        print(f"启动失败: {exc}", file=sys.stderr)
        raise

    server = ThreadingHTTPServer(("127.0.0.1", PORT), ReviewHandler)
    url = f"http://127.0.0.1:{PORT}/"
    print("=" * 60)
    print(" LVBench 标注检查工具")
    print(f" 打开浏览器: {url}")
    print(f" 工作副本:   {REVIEWED_JSON}")
    print(f" 进度文件:   {PROGRESS_JSON}")
    print(f" 日志目录:   {LOG_DIR}")
    print(" 按 Ctrl+C 结束")
    print("=" * 60)

    threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n已退出")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
