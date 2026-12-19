import os
import shutil
from app import app, load_config

SITE_DIR = "_site"


def build():
    print("Building static site...")
    with app.test_client() as client:
        response = client.get("/")
        if response.status_code != 200:
            raise SystemExit(
                f"Failed to build index.html. Status code: {response.status_code}"
            )

        html = response.data.decode("utf-8")

    with open("index.html", "w", encoding="utf-8") as f:
        f.write(html)

    if os.path.exists(SITE_DIR):
        shutil.rmtree(SITE_DIR)
    os.makedirs(SITE_DIR, exist_ok=True)

    with open(os.path.join(SITE_DIR, "index.html"), "w", encoding="utf-8") as f:
        f.write(html)

    # Copy only the CSS, images, and the single active song into _site/
    style_src = os.path.join("static", "name", "style.css")
    style_dst = os.path.join(SITE_DIR, "static", "name", "style.css")
    os.makedirs(os.path.dirname(style_dst), exist_ok=True)
    shutil.copy2(style_src, style_dst)

    images_src = os.path.join("static", "name", "images")
    images_dst = os.path.join(SITE_DIR, "static", "name", "images")
    if os.path.isdir(images_src):
        shutil.copytree(images_src, images_dst)

    config = load_config()
    song_src = config["song"]
    if os.path.exists(song_src):
        song_dst = os.path.join(SITE_DIR, song_src)
        os.makedirs(os.path.dirname(song_dst), exist_ok=True)
        shutil.copy2(song_src, song_dst)
    else:
        print(f"Warning: configured song not found: {song_src}")

    print(f"Successfully built index.html and {SITE_DIR}/")


if __name__ == "__main__":
    build()
