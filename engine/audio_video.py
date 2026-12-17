"""
audio_video.py
ffmpeg helpers: pull the soundtrack out of the source video and mux rendered
frames + soundtrack into an MP4.
"""

import os
import shutil
import subprocess


def _ffmpeg():
    exe = shutil.which("ffmpeg")
    if not exe:
        raise RuntimeError("ffmpeg not found in PATH (install it: sudo pacman -S ffmpeg / apt install ffmpeg)")
    return exe


def has_audio_stream(video_path):
    """True if the file contains at least one audio stream."""
    probe = shutil.which("ffprobe")
    if not probe:
        return True  # let ffmpeg decide
    res = subprocess.run(
        [probe, "-v", "error", "-select_streams", "a", "-show_entries", "stream=index", "-of", "csv=p=0", video_path],
        capture_output=True, text=True,
    )
    return bool(res.stdout.strip())


def extract_audio_from_video(video_path, out_audio_path, audio_bitrate="192k"):
    """
    Extract the audio track. Stream-copies (instant, lossless) when the codec
    fits the container, otherwise re-encodes to AAC 192k.
    Returns False if the video has no audio.
    """
    if not os.path.exists(video_path):
        raise FileNotFoundError(f"Video not found: {video_path}")
    if not has_audio_stream(video_path):
        return False

    base = [_ffmpeg(), "-y", "-loglevel", "error", "-i", video_path, "-vn", "-map", "0:a:0"]
    res = subprocess.run(base + ["-c:a", "copy", out_audio_path], capture_output=True, text=True)
    if res.returncode != 0:
        res = subprocess.run(base + ["-c:a", "aac", "-b:a", str(audio_bitrate), out_audio_path], capture_output=True, text=True)
        if res.returncode != 0:
            raise RuntimeError(f"ffmpeg audio extraction failed:\n{res.stderr[-800:]}")
    return True


# studio_v4_encoding
def mux_frames_with_audio(
    frame_pattern, audio_path, out_video_path, fps=30, start_number=0, audio_offset_s=0.0,
    *, frame_count=None, overwrite=True, video_codec="h264", video_crf=18,
    video_preset="medium", audio_bitrate="192k", output_fps=None, audio_offset_ms=0.0,
):
    if not (0 < float(fps) <= 240):
        raise ValueError("Frame rate must be greater than 0 and no more than 240 FPS.")
    if frame_count is not None and int(frame_count) < 1:
        raise ValueError("Frame count must be a positive integer.")
    if int(video_crf) < 0 or int(video_crf) > 51:
        raise ValueError("Video CRF must be between 0 and 51.")

    os.makedirs(os.path.dirname(os.path.abspath(out_video_path)), exist_ok=True)
    cmd = [
        _ffmpeg(), "-y" if overwrite else "-n", "-hide_banner", "-loglevel", "error",
        "-framerate", str(float(fps)), "-start_number", str(int(start_number)),
        "-i", frame_pattern,
    ]
    if audio_path and os.path.isfile(audio_path):
        if audio_offset_ms:
            cmd += ["-itsoffset", f"{float(audio_offset_ms) / 1000.0:.6f}"]
        if audio_offset_s:
            cmd += ["-ss", f"{float(audio_offset_s):.6f}"]
        cmd += [
            "-i", audio_path, "-map", "0:v:0", "-map", "1:a:0",
            "-c:a", "aac", "-b:a", str(audio_bitrate), "-af", "apad", "-shortest",
        ]
    else:
        cmd += ["-map", "0:v:0"]

    if frame_count is not None:
        cmd += ["-frames:v", str(int(frame_count))]
    if output_fps is not None and float(output_fps) > 0:
        cmd += ["-vf", f"fps={float(output_fps):g}"]

    codec = "libx265" if str(video_codec).lower() in ("h265", "hevc", "libx265") else "libx264"
    cmd += [
        "-c:v", codec, "-preset", str(video_preset), "-pix_fmt", "yuv420p",
        "-crf", str(int(video_crf)),
    ]
    if codec == "libx265":
        cmd += ["-tag:v", "hvc1"]
    cmd += ["-movflags", "+faststart", out_video_path]

    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError(f"ffmpeg mux failed:\n{(result.stderr or '')[-1200:]}")
    return out_video_path


