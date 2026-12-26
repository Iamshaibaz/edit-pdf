import os

os.environ.setdefault("ORT_DISABLE_TELEMETRY", "1")   # finding tables loads ONNX Runtime, which would report to Microsoft
