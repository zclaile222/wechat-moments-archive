"""Offline adapters. One result per visible region, never a guessed post."""
import asyncio
from contextlib import closing
import io
import re
from PIL import Image, ImageOps

def engine():
    from winrt.windows.globalization import Language
    from winrt.windows.media.ocr import OcrEngine
    result = OcrEngine.try_create_from_language(Language("zh-Hans-CN"))
    if result is None:
        raise RuntimeError("本机缺少简体中文 OCR，已留存原件")
    return result

async def recognize(image, ocr):
    from winrt.windows.storage.streams import InMemoryRandomAccessStream, DataWriter
    from winrt.windows.graphics.imaging import BitmapDecoder
    buf = io.BytesIO()
    image.convert("RGB").save(buf, format="PNG")
    with InMemoryRandomAccessStream() as stream:
        writer = DataWriter(stream)
        writer.write_bytes(buf.getvalue())
        await writer.store_async()
        writer.detach_stream()
        stream.seek(0)
        decoder = await BitmapDecoder.create_async(stream)
        with await decoder.get_software_bitmap_async() as bitmap:
            result = await ocr.recognize_async(bitmap)
            return "\n".join(re.sub(r"(?<=[\u3400-\u9fff]) +(?=[\u3400-\u9fff])","",line.text)
                             for line in result.lines)

def scan(path, video=False):
    ocr = engine()
    if not video:
        with Image.open(path) as source:
            image = ImageOps.exif_transpose(source)
            w, h = image.size
            for y in range(0,h,3900):
                for x in range(0,w,3900):
                    area=(x,y,min(x+4000,w),min(y+4000,h))
                    yield str(area), asyncio.run(recognize(image.crop(area),ocr)), "按显示方向像素定位，分块有重叠。动图仅首帧"
        return
    with closing(samples(path)) as frames:
        for loc,im in frames:
            im.thumbnail((3000,3000))
            yield loc,asyncio.run(recognize(im,ocr)),"仅前 60 秒约每 2 秒取样，未转写声音"

def samples(path):
    import av
    fmt = {".mkv":"matroska",".webm":"matroska",".avi":"avi"}.get(path.suffix.lower(),"mov")
    with path.open("rb") as f, av.open(f,format=fmt,options={"protocol_whitelist":"pipe"}) as src:
        due = 0
        start = None
        for frame in src.decode(video=0):
            if frame.time is None:
                continue
            if start is None:
                start = frame.time
            at=frame.time-start
            if at >= 60:
                break
            if at+0.001 < due:
                continue
            yield f"{at:.2f} 秒",frame.to_image()
            due = at + 2

def preview(path,kind,loc):
    if kind=="图片":
        with Image.open(path) as src:
            return ImageOps.exif_transpose(src).crop(tuple(map(int,re.findall(r"\d+",loc))))
    with closing(samples(path)) as frames:
        for key,im in frames:
            if key==loc:
                return im
    raise ValueError("未定位到该画面，请查看原件")

