"""
Give a browser recording (WebM from MediaRecorder) its length, without FFmpeg.

MediaRecorder writes WebM files as a live stream: the header has no Duration, so players show "0:00" or "∞"
and cannot seek well. This module reads the file's structure (EBML), finds the time of the last frame and
writes a Duration element into the Segment Info. It is pure Python and needs no extra programs.

It only edits files whose layout it fully understands (no SeekHead or Cues pointing past the Info element),
writes to a temporary file first, and replaces the original only when the new file checks out.
"""
from __future__ import annotations

import os
import struct
from pathlib import Path

EBML, SEGMENT, SEEKHEAD, INFO, TRACKS, CLUSTER, CUES, TAGS, CHAPTERS, ATTACHMENTS = (
    0x1A45DFA3, 0x18538067, 0x114D9B74, 0x1549A966, 0x1654AE6B, 0x1F43B675, 0x1C53BB6B, 0x1254C367, 0x1043A770, 0x1941A469)
TIMECODE_SCALE, DURATION = 0x2AD7B1, 0x4489
CL_TIMECODE, SIMPLEBLOCK, BLOCKGROUP, BLOCK, BLOCKDURATION = 0xE7, 0xA3, 0xA0, 0xA1, 0x9B
TOP_LEVEL = {SEEKHEAD, INFO, TRACKS, CLUSTER, CUES, TAGS, CHAPTERS, ATTACHMENTS, 0xEC}


class _Reader:
    def __init__(self, fh, size):
        self.f, self.size = fh, size

    def tell(self):
        return self.f.tell()

    def seek(self, pos):
        self.f.seek(pos)

    def read(self, n):
        b = self.f.read(n)
        if len(b) != n:
            raise EOFError
        return b

    def vint(self, keep_marker=False):
        """Returns (value, length, unknown_size)."""
        first = self.read(1)[0]
        if first == 0:
            raise ValueError('bad EBML number')
        length = 1
        mask = 0x80
        while not first & mask:
            mask >>= 1
            length += 1
        value = first if keep_marker else first & (mask - 1)
        rest = self.read(length - 1)
        for b in rest:
            value = (value << 8) | b
        unknown = not keep_marker and value == (1 << (7 * length)) - 1
        return value, length, unknown

    def element(self):
        start = self.tell()
        eid, _, _ = self.vint(keep_marker=True)
        size, _, unknown = self.vint()
        return eid, start, self.tell(), (None if unknown else size)


def _uint(b):
    return int.from_bytes(b, 'big') if b else 0


def _size_vint8(n):
    """An 8-byte EBML size (fits any size we write)."""
    return bytes([0x01]) + n.to_bytes(7, 'big')


def inspect(path):
    """Read the structure. Returns a dict, or None when the file is not a WebM this module can handle."""
    path = Path(path)
    total = path.stat().st_size
    with open(path, 'rb') as fh:
        r = _Reader(fh, total)
        try:
            eid, _, data, size = r.element()
            if eid != EBML or size is None:
                return None
            r.seek(data + size)
            eid, seg_start, seg_data, seg_size = r.element()
            if eid != SEGMENT:
                return None
        except (EOFError, ValueError):
            return None
        seg_end = total if seg_size is None else min(total, seg_data + seg_size)
        info = {'seg_start': seg_start, 'seg_data': seg_data, 'seg_size': seg_size, 'seg_header_end': seg_data,
                'info': None, 'scale': 1_000_000, 'duration': None, 'last': None, 'gap': None,
                'has_seekhead': False, 'has_cues': False, 'clusters': 0}
        pos = seg_data
        last_ts = None
        gaps = []
        while pos < seg_end:
            r.seek(pos)
            try:
                eid, start, data, size = r.element()
            except (EOFError, ValueError):
                break
            if eid == SEEKHEAD:
                info['has_seekhead'] = True
            elif eid == CUES:
                info['has_cues'] = True
            if eid == INFO and size is not None:
                info['info'] = (start, data, size)
                p = data
                while p < data + size:
                    r.seek(p)
                    try:
                        cid, _, cdata, csize = r.element()
                    except (EOFError, ValueError):
                        break
                    if csize is None:
                        break
                    r.seek(cdata)
                    raw = r.read(csize) if csize <= 16 else b''
                    if cid == TIMECODE_SCALE:
                        info['scale'] = _uint(raw) or 1_000_000
                    elif cid == DURATION and csize in (4, 8):
                        info['duration'] = struct.unpack('>f' if csize == 4 else '>d', raw)[0]
                    p = cdata + csize
            if eid == CLUSTER:
                info['clusters'] += 1
                cl_tc = 0
                p = data
                end = seg_end if size is None else min(seg_end, data + size)
                while p < end:
                    r.seek(p)
                    try:
                        cid, cstart, cdata, csize = r.element()
                    except (EOFError, ValueError):
                        p = seg_end
                        break
                    if size is None and cid in TOP_LEVEL | {CLUSTER}:
                        break                                    # next top-level element: this cluster has ended
                    if csize is None:
                        p = seg_end
                        break
                    if cid == CL_TIMECODE:
                        r.seek(cdata)
                        cl_tc = _uint(r.read(csize))
                    elif cid in (SIMPLEBLOCK, BLOCKGROUP):
                        bdata = cdata
                        if cid == BLOCKGROUP:                    # find the Block inside
                            q, bdata = cdata, None
                            while q < cdata + csize:
                                r.seek(q)
                                bid, _, bd, bs = r.element()
                                if bs is None:
                                    break
                                if bid == BLOCK:
                                    bdata = bd
                                q = bd + bs
                        if bdata is not None:
                            r.seek(bdata)
                            r.vint()                             # track number
                            rel = struct.unpack('>h', r.read(2))[0]
                            ts = cl_tc + rel
                            if last_ts is not None and 0 < ts - last_ts < 2000:
                                gaps.append(ts - last_ts)
                            last_ts = ts if last_ts is None else max(last_ts, ts)
                    p = cdata + csize
                pos = p if size is None else data + size
                continue
            if size is None:
                break
            pos = data + size
        info['last'] = last_ts
        if gaps:
            gaps.sort()
            info['gap'] = gaps[len(gaps) // 2]
        return info


def fix(path) -> bool:
    """Write the Duration into a WebM file that lacks one. Returns True when the file was changed."""
    path = Path(path)
    if not path.is_file() or path.stat().st_size == 0:
        return False
    info = inspect(path)
    if not info or not info['info'] or info['last'] is None:
        return False
    if info['duration'] and info['duration'] > 0 and info['duration'] != float('inf'):
        return False                                             # already has a length
    if info['has_seekhead'] or info['has_cues']:
        return False                                             # positions would move; leave it to FFmpeg
    duration = float(info['last'] + (info['gap'] or 33))         # time of the last frame + one frame
    i_start, i_data, i_size = info['info']
    dur_el = bytes([0x44, 0x89, 0x88]) + struct.pack('>d', duration)
    new_info = bytes([0x15, 0x49, 0xA9, 0x66]) + _size_vint8(i_size + len(dur_el))
    tmp = path.with_name(path.stem + '.len' + path.suffix)
    try:
        with open(path, 'rb') as src, open(tmp, 'wb') as out:
            if info['seg_size'] is None:
                out.write(src.read(i_start))
            else:                                                # a known Segment size grows by the same amount
                out.write(src.read(info['seg_start']))
                grow = (len(new_info) + i_size + len(dur_el)) - (i_data - i_start + i_size)
                out.write(bytes([0x18, 0x53, 0x80, 0x67]) + _size_vint8(info['seg_size'] + grow))
                src.seek(info['seg_data'])
                out.write(src.read(i_start - info['seg_data']))
            out.write(new_info)
            src.seek(i_data)
            out.write(src.read(i_size))
            out.write(dur_el)
            while True:
                block = src.read(1024 * 1024)
                if not block:
                    break
                out.write(block)
        check = inspect(tmp)
        if not check or not check['duration'] or abs(check['duration'] - duration) > 1 or check['last'] != info['last']:
            tmp.unlink(missing_ok=True)
            return False
        os.replace(tmp, path)
        return True
    except OSError:
        tmp.unlink(missing_ok=True)
        return False


def seconds(path):
    """Length of the recording in seconds from its Duration element, or None."""
    info = inspect(path)
    if not info or not info['duration']:
        return None
    return info['duration'] * info['scale'] / 1e9
