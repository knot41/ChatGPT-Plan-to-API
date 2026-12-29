from io import BytesIO
from unittest.mock import Mock

import pytest

from examples.vln import decide, encode_rgb
from vlm_gateway import image_part


def test_rgb():
    np = pytest.importorskip("numpy")
    Image = pytest.importorskip("PIL.Image")
    arr = np.zeros((128, 128, 3), dtype=np.uint8)
    arr[:, :, 0] = 255
    data = encode_rgb(arr)
    assert image_part(data)["image_url"].startswith("data:image/png;base64,")
    assert Image.open(BytesIO(data)).getpixel((0, 0)) == (255, 0, 0)
    with pytest.raises(ValueError):
        encode_rgb(arr[:, :, 0])


def test_action():
    client = Mock()
    client.generate.return_value.output_text = "TURN_LEFT\n"
    assert decide(client, "test", "go left", [b"data"], []) == "TURN_LEFT"
    client.generate.return_value.output_text = "turn sideways"
    with pytest.raises(ValueError):
        decide(client, "test", "go left", [b"data"], [])


def test_lossless_opt_in():
    import base64

    Image = pytest.importorskip("PIL.Image")
    image = Image.new("RGB", (320, 240), "blue")
    buf = BytesIO()
    image.save(buf, "PNG")
    url = image_part(buf.getvalue(), lossless_webp=True)["image_url"]
    payload = base64.b64decode(url.split(",")[1])
    assert len(payload) <= len(buf.getvalue())
    assert Image.open(BytesIO(payload)).convert("RGB").tobytes() == image.tobytes()
