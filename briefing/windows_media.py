"""Read snapshots from a local video via the system media components. No playback."""
import asyncio
from datetime import timedelta
import io
from PIL import Image,ImageChops
from winrt.windows.media.editing import MediaClip,MediaComposition,VideoFramePrecision
from winrt.windows.storage import StorageFile
from winrt.windows.storage.streams import DataReader

async def open_video(p):
    local=p.resolve()
    if not local.is_file() or str(local).startswith("\\\\"):raise ValueError("只支持本机视频文件")
    f=await StorageFile.get_file_from_path_async(str(local))
    clip=await MediaClip.create_from_file_async(f)
    prop=clip.get_video_encoding_properties()
    if not prop or prop.width<1 or prop.height<1:raise ValueError("无可读取的画面")
    timeline=MediaComposition()
    timeline.clips.append(clip)
    scale=min(1.0,2800/max(prop.width,prop.height))
    w,h=(int(prop.width*scale),int(prop.height*scale)) if scale<1 else (0,0)
    return timeline,w,h

async def frame(timeline,at,w,h):
    with await timeline.get_thumbnail_async(timedelta(seconds=at),w,h,VideoFramePrecision.NEAREST_FRAME) as stream:
        if not 0<stream.size<40*1024**2:raise ValueError("视频帧无效")
        with DataReader(stream) as reader:
            n=await reader.load_async(stream.size)
            buf=bytearray(n)
            reader.read_bytes(buf)
            with Image.open(io.BytesIO(buf)) as shot:return shot.convert("RGB")

def frames(path,check):
    with asyncio.Runner() as runner:
        seq,w,h=runner.run(open_video(path))
        try:
            at=0
            end=seq.duration.total_seconds()
            while at<end:
                check()
                yield at,runner.run(frame(seq,at,w,h))
                at+=2
        finally:seq.clips.clear()

