"""Headless orthographic depth rendering of evaluated Blender meshes. Run in job folder."""

import cv2
import numba
import numpy as np
from PIL import Image, ImageDraw, ImageFont


@numba.njit(cache=True)
def render(z, sh, p, t, n):
    for a, b, c in t:
        x, y, d = p[a]
        u, v, e = p[b]
        r, s, f = p[c]
        det = (u - x) * (s - y) - (r - x) * (v - y)
        if abs(det) < 1e-7:
            continue
        for j in range(
            max(0, int(min(y, v, s))), min(z.shape[0], int(max(y, v, s)) + 1)
        ):
            for i in range(
                max(0, int(min(x, u, r))), min(z.shape[1], int(max(x, u, r)) + 1)
            ):
                h = ((i - x) * (s - y) - (j - y) * (r - x)) / det
                k = ((j - y) * (u - x) - (i - x) * (v - y)) / det
                if h < 0 or k < 0 or h + k > 1:
                    continue
                l = 1 - h - k
                depth = l * d + h * e + k * f
                if depth > z[j, i]:
                    z[j, i] = depth
                    sh[j, i] = l * n[a] + h * n[b] + k * n[c]


def obj(name):
    data = np.load(name + ".npz")
    v, t = data["v"], data["t"]
    a, b, c = v[t].transpose(1, 0, 2)
    n = np.cross(b - a, c - a)
    norm = np.zeros_like(v)
    for i in range(3):
        np.add.at(norm, t[:, i], n)
    return v, t, norm / np.maximum(1e-10, np.linalg.norm(norm, axis=1, keepdims=True))


car = obj("truck")
cloth = obj("cover")
center = (car[0].max(0) + car[0].min(0)) / 2


def view(direction, w, h, size, alpha=1):
    eye = np.array(direction) / np.linalg.norm(direction)
    right = np.cross([0, 0, 1], eye)
    right /= np.linalg.norm(right)
    mat = np.array([right, np.cross(right, eye), eye]).T
    imgs = []
    for (v, t, n), col in zip([car, cloth], [[90, 98, 110], [45, 146, 213]]):
        p = (v - center) @ mat * (w / size) + [w / 2, h / 2, 0]
        light = n @ mat
        light *= np.sign(light[:, 2:])
        lum = 0.69 + 0.46 * light @ np.array([-0.42, -0.75, 0.47])
        z = np.full((h, w), -1e5)
        sh = np.zeros_like(z)
        render(z, sh, p, t, lum)
        for rad in (3, 12, 35):
            diff = cv2.GaussianBlur(z.astype("float32"), (0, 0), rad) - z
            sh *= 1 - 0.21 * np.clip(diff / (rad * 0.55), 0, 1)
        imgs.append((z, sh[:, :, None] * col))
    (a, x), (b, y) = imgs
    bg = np.where((a > -1e4)[:, :, None], x, [246, 248, 250])
    return np.uint8(
        np.clip(np.where((b > a)[:, :, None], y * alpha + bg * (1 - alpha), bg), 0, 255)
    )


def save(name, im):
    Image.fromarray(im).save(name + ".png")


length = np.ptp(car[0][:, 1])
width = np.ptp(car[0][:, 0])
height = np.ptp(car[0][:, 2])
canvas = Image.new("RGB", (1920, 1728), "#f6f8fa")
draw = ImageDraw.Draw(canvas)
font = ImageFont.truetype("C:/Windows/Fonts/arial.ttf", 24)
for i, (name, direction) in enumerate(
    [
        ("left", [1, 0, 0]),
        ("right", [-1, 0, 0]),
        ("front", [0, -1, 0]),
        ("rear", [0, 1, 0]),
        ("front-left", [1, -0.78, 0.48]),
        ("rear-right", [-1, 0.78, -0.31]),
    ]
):
    size = max(length * 1.16, height * 2.25)
    if i in (2, 3):
        size = max(width * 1.22, height * 2.25)
    if i >= 4:
        size = max(np.hypot(length, width) * 1.14, (height + length * 0.4) * 1.98)
    img = Image.fromarray(view(direction, 1600, 880, size))
    img.save(name + ".png")
    x, y = i % 2 * 960, i // 2 * 576
    canvas.paste(img.resize((960, 528), Image.Resampling.LANCZOS), (x, y + 48))
    draw.text((x + 40, y + 16), name.upper(), font=font, fill="#254667")
canvas.save("six.png")
save("overlay", view([1, 0, 0], 1600, 880, max(length * 1.16, height * 2.25), 0.38))
