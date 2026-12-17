"""Перепаковка фото в JPEG с метаданными как у iPhone."""
import io
import math
import random
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import piexif
from PIL import Image, ImageOps

try:
    from pillow_heif import register_heif_opener
    register_heif_opener()
except Exception:
    pass

# Данные камер. back = основная (1x), front = фронталка (селфи)
MODELS = {
    "iPhone 13 Pro": {
        "back": (5.7, 1.5, 26, "iPhone 13 Pro back triple camera 5.7mm f/1.5"),
        "front": (2.71, 2.2, 23, "iPhone 13 Pro front camera 2.71mm f/2.2"),
        "spec": (1.57, 9.0, 1.5, 2.8),
    },
    "iPhone 14 Pro": {
        "back": (6.86, 1.78, 24, "iPhone 14 Pro back triple camera 6.86mm f/1.78"),
        "front": (2.69, 1.9, 23, "iPhone 14 Pro front camera 2.69mm f/1.9"),
        "spec": (1.54, 9.0, 1.78, 2.8),
    },
    "iPhone 15 Pro": {
        "back": (6.765, 1.78, 24, "iPhone 15 Pro back triple camera 6.765mm f/1.78"),
        "front": (2.69, 1.9, 23, "iPhone 15 Pro front camera 2.69mm f/1.9"),
        "spec": (1.57, 9.0, 1.78, 2.8),
    },
    "iPhone 15 Pro Max": {
        "back": (6.765, 1.78, 24, "iPhone 15 Pro Max back triple camera 6.765mm f/1.78"),
        "front": (2.69, 1.9, 23, "iPhone 15 Pro Max front camera 2.69mm f/1.9"),
        "spec": (2.22, 15.66, 1.78, 2.8),
    },
    "iPhone 16 Pro": {
        "back": (6.765, 1.78, 24, "iPhone 16 Pro back triple camera 6.765mm f/1.78"),
        "front": (2.69, 1.9, 23, "iPhone 16 Pro front camera 2.69mm f/1.9"),
        "spec": (2.22, 15.66, 1.78, 2.8),
    },
    "iPhone 16 Pro Max": {
        "back": (6.765, 1.78, 24, "iPhone 16 Pro Max back triple camera 6.765mm f/1.78"),
        "front": (2.69, 1.9, 23, "iPhone 16 Pro Max front camera 2.69mm f/1.9"),
        "spec": (2.22, 15.66, 1.78, 2.8),
    },
}
IOS_VERSIONS = ["18.6.2", "26.1", "26.2"]

# (выдержка 1/x, ISO) — правдоподобные пары: от тёмной комнаты до улицы
EXPOSURES = [(30, 640), (40, 500), (50, 400), (60, 320), (60, 250), (100, 200),
             (120, 160), (125, 100), (180, 80), (250, 64), (500, 50), (1000, 40)]


def _rat(x, den=1000000):
    return (int(round(x * den)), den)


def _srat(x, den=100000):
    return (int(round(x * den)), den)


def _deg(value):
    value = abs(value)
    d = int(value)
    m = int((value - d) * 60)
    s = (value - d - m / 60) * 3600
    return ((d, 1), (m, 1), (int(round(s * 100)), 100))


def _flatten(img):
    img = ImageOps.exif_transpose(img)
    if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
        img = img.convert("RGBA")
        bg = Image.new("RGB", img.size, (255, 255, 255))
        bg.paste(img, mask=img.split()[-1])
        return bg
    return img.convert("RGB")


def _strip_jfif(data: bytes) -> bytes:
    """Убирает блок JFIF (у настоящих фото с iPhone его нет)."""
    if data[2:4] == b"\xff\xe0":
        seg_len = int.from_bytes(data[4:6], "big")
        return data[:2] + data[4 + seg_len:]
    return data


def make_iphone_jpeg(src: bytes, settings: dict):
    """Возвращает (jpeg_bytes, имя_файла, описание)."""
    model = settings.get("model", "iPhone 15 Pro")
    cam = settings.get("camera", "back")
    info = MODELS[model]
    focal, fnum, f35, lens_model = info[cam]

    img = _flatten(Image.open(io.BytesIO(src)))
    w, h = img.size

    tz = ZoneInfo(settings.get("timezone", "America/New_York"))
    now = datetime.now(tz)
    # Случайное дневное время (9:00–21:30) сегодня или вчера, но не в будущем
    shot = now.replace(hour=random.randint(9, 21), minute=random.randint(0, 59),
                       second=random.randint(0, 59), microsecond=0)
    shot -= timedelta(days=random.randint(0, 1))
    while shot > now - timedelta(minutes=5):
        shot -= timedelta(days=1)
    off = shot.strftime("%z")
    offset = f"{off[:3]}:{off[3:]}"
    stamp = shot.strftime("%Y:%m:%d %H:%M:%S")
    subsec = str(random.randint(100, 999))

    t_den, iso = random.choice(EXPOSURES)
    tv = math.log2(t_den)
    av = 2 * math.log2(fnum)
    sv = math.log2(iso / 3.125)
    bv = av + tv - sv + random.uniform(-0.3, 0.3)

    zeroth = {
        piexif.ImageIFD.Make: "Apple",
        piexif.ImageIFD.Model: model,
        piexif.ImageIFD.Orientation: 1,
        piexif.ImageIFD.XResolution: (72, 1),
        piexif.ImageIFD.YResolution: (72, 1),
        piexif.ImageIFD.ResolutionUnit: 2,
        piexif.ImageIFD.Software: settings.get("ios") or random.choice(IOS_VERSIONS),
        piexif.ImageIFD.DateTime: stamp,
        piexif.ImageIFD.HostComputer: model,
        piexif.ImageIFD.YCbCrPositioning: 1,
    }
    cx, cy = w // 2 + random.randint(-40, 40), h // 2 + random.randint(-40, 40)
    exif = {
        piexif.ExifIFD.ExposureTime: (1, t_den),
        piexif.ExifIFD.FNumber: _rat(fnum, 100),
        piexif.ExifIFD.ExposureProgram: 2,
        piexif.ExifIFD.ISOSpeedRatings: iso,
        piexif.ExifIFD.ExifVersion: b"0232",
        piexif.ExifIFD.DateTimeOriginal: stamp,
        piexif.ExifIFD.DateTimeDigitized: stamp,
        piexif.ExifIFD.OffsetTime: offset,
        piexif.ExifIFD.OffsetTimeOriginal: offset,
        piexif.ExifIFD.OffsetTimeDigitized: offset,
        piexif.ExifIFD.ComponentsConfiguration: b"\x01\x02\x03\x00",
        piexif.ExifIFD.ShutterSpeedValue: _srat(tv),
        piexif.ExifIFD.ApertureValue: _rat(av, 100000),
        piexif.ExifIFD.BrightnessValue: _srat(bv),
        piexif.ExifIFD.ExposureBiasValue: (0, 1),
        piexif.ExifIFD.MeteringMode: 5,
        piexif.ExifIFD.Flash: 16,
        piexif.ExifIFD.FocalLength: _rat(focal, 1000),
        piexif.ExifIFD.SubjectArea: (cx, cy, min(w, h) // 2, min(w, h) // 3),
        piexif.ExifIFD.SubSecTimeOriginal: subsec,
        piexif.ExifIFD.SubSecTimeDigitized: subsec,
        piexif.ExifIFD.FlashpixVersion: b"0100",
        piexif.ExifIFD.ColorSpace: 1,
        piexif.ExifIFD.PixelXDimension: w,
        piexif.ExifIFD.PixelYDimension: h,
        piexif.ExifIFD.SensingMethod: 2,
        piexif.ExifIFD.SceneType: b"\x01",
        piexif.ExifIFD.ExposureMode: 0,
        piexif.ExifIFD.WhiteBalance: 0,
        piexif.ExifIFD.FocalLengthIn35mmFilm: f35,
        piexif.ExifIFD.LensSpecification: tuple(
            _rat(v, 100000) for v in (info["spec"] if cam == "back"
                                      else (focal, focal, fnum, fnum))),
        piexif.ExifIFD.LensMake: "Apple",
        piexif.ExifIFD.LensModel: lens_model,
    }

    gps = {}
    if settings.get("gps"):
        lat, lon = settings["gps"]
        lat += random.uniform(-0.00015, 0.00015)  # ~10-15 м разброс, как у живого GPS
        lon += random.uniform(-0.00015, 0.00015)
        utc = shot.astimezone(ZoneInfo("UTC"))
        gps = {
            piexif.GPSIFD.GPSLatitudeRef: "N" if lat >= 0 else "S",
            piexif.GPSIFD.GPSLatitude: _deg(lat),
            piexif.GPSIFD.GPSLongitudeRef: "E" if lon >= 0 else "W",
            piexif.GPSIFD.GPSLongitude: _deg(lon),
            piexif.GPSIFD.GPSAltitudeRef: 0,
            piexif.GPSIFD.GPSAltitude: _rat(random.uniform(5, 60), 1000),
            piexif.GPSIFD.GPSTimeStamp: ((utc.hour, 1), (utc.minute, 1), (utc.second, 1)),
            piexif.GPSIFD.GPSSpeedRef: "K",
            piexif.GPSIFD.GPSSpeed: (0, 1),
            piexif.GPSIFD.GPSImgDirectionRef: "T",
            piexif.GPSIFD.GPSImgDirection: _rat(random.uniform(0, 359.9), 1000),
            piexif.GPSIFD.GPSDestBearingRef: "T",
            piexif.GPSIFD.GPSDestBearing: _rat(random.uniform(0, 359.9), 1000),
            piexif.GPSIFD.GPSDateStamp: utc.strftime("%Y:%m:%d"),
            piexif.GPSIFD.GPSHPositioningError: _rat(random.uniform(3, 15), 1000),
        }

    # Миниатюра внутри файла, как у iPhone
    thumb = img.copy()
    thumb.thumbnail((160, 160))
    tb = io.BytesIO()
    thumb.save(tb, "JPEG", quality=80)
    first = {
        piexif.ImageIFD.Compression: 6,
        piexif.ImageIFD.XResolution: (72, 1),
        piexif.ImageIFD.YResolution: (72, 1),
        piexif.ImageIFD.ResolutionUnit: 2,
    }

    exif_bytes = piexif.dump({"0th": zeroth, "Exif": exif, "GPS": gps,
                              "1st": first, "thumbnail": tb.getvalue()})
    out = io.BytesIO()
    img.save(out, "JPEG", quality=93, subsampling=2, exif=exif_bytes)
    data = _strip_jfif(out.getvalue())

    name = f"IMG_{random.randint(1000, 9999)}.JPG"
    cam_ru = "основная камера" if cam == "back" else "фронталка"
    desc = (f"{model}, {cam_ru}\n{shot.strftime('%d.%m.%Y %H:%M')} ({offset})\n"
            f"{w}×{h}, ISO {iso}, 1/{t_den} c\nGPS: {'да' if gps else 'нет'}")
    return data, name, desc
