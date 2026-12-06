"""Tầng 1: Nhận diện văn bản bao bì bằng Surya OCR."""
import time
from pathlib import Path

from PIL import Image, ImageOps, UnidentifiedImageError

MIN_CONFIDENCE = 0.40
MAX_IMAGE_SIDE = 1800


def prepare_image(image_path) -> Image.Image:
    """Mở ảnh an toàn, tự xoay theo EXIF, chuyển RGB và thu nhỏ nếu vượt MAX_IMAGE_SIDE."""
    try:
        with Image.open(image_path) as raw_img:
            image = ImageOps.exif_transpose(raw_img).convert("RGB")
    except (UnidentifiedImageError, OSError) as exc:
        raise ValueError(
            "Định dạng ảnh không hợp lệ hoặc ảnh bị hỏng. Vui lòng chọn ảnh JPG, PNG hoặc WebP."
        ) from exc

    if max(image.size) > MAX_IMAGE_SIDE:
        image.thumbnail((MAX_IMAGE_SIDE, MAX_IMAGE_SIDE), Image.Resampling.LANCZOS)
    return image


class SuryaOCR:
    def __init__(self):
        print("Đang nạp Surya OCR...")
        from surya.detection import DetectionPredictor
        from surya.foundation import FoundationPredictor
        from surya.recognition import RecognitionPredictor

        self.det = DetectionPredictor()
        self.rec = RecognitionPredictor(FoundationPredictor())

    def extract(self, image_path):
        image_path = Path(image_path)
        image = prepare_image(image_path)
        start = time.time()
        preds = self.rec([image], det_predictor=self.det)
        elapsed = time.time() - start

        lines = []
        for pred in preds:
            for line in pred.text_lines:
                text = (line.text or "").strip()
                conf = float(line.confidence or 0)
                if text and conf >= MIN_CONFIDENCE:
                    lines.append(
                        {
                            "text": text,
                            "confidence": round(conf, 3),
                            "bbox": list(map(float, line.bbox)),
                        }
                    )

        avg = sum(l["confidence"] for l in lines) / len(lines) if lines else 0.0
        return {
            "image": image_path.name,
            "lines": lines,
            "raw_text": "\n".join(l["text"] for l in lines),
            "avg_confidence": round(avg, 3),
            "ocr_time": round(elapsed, 2),
        }
