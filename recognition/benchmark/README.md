# Model benchmark

Compares embedding models (DINOv2 small / base / large) on your own gear: which item is it, and does the Take/Return photo check accept good photos and refuse wrong ones.

Put your files in `benchmark/data/` (not committed):

```
benchmark/data/Sony FX3/video.mp4          the enrolment video, filmed the way an admin would
benchmark/data/Sony FX3/catalogue.jpg      optional catalogue photo
benchmark/data/Sony FX3/photos/*.jpg       10+ real photos of it, the way people take them when taking or returning gear
benchmark/data/_other/*.jpg                photos with none of the items: desk, bag, other gear
```

Use at least 2 items, ideally including look-alikes (two camera bodies, two lenses). Run:

```
cd recognition && ../selfhost/venv/bin/python -m benchmark.run --models small,base
```

The first run of each model downloads it (base about 350 MB, large about 1.2 GB).
