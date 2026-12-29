"""Export the LR-ASD active-speaker model to the ONNX file shipped in openshorts/models.

Only needed to regenerate the file. It wants PyTorch, which OpenShorts itself does not use:

    git clone https://github.com/Junhua-Liao/LR-ASD /tmp/LR-ASD
    uv run --no-project --with torch --with onnx --with onnxruntime \
        python tools/export_asd.py /tmp/LR-ASD openshorts/models/lr_asd_talkset.onnx
"""

import sys
from pathlib import Path

import numpy as np
import torch
from torch import nn


class Exported(nn.Module):
    """Audio (B, 4T, 13) + faces (B, T, 112, 112) -> speaking logit per video frame (B, T)."""

    def __init__(self, asd: nn.Module):
        super().__init__()
        self.asd = asd
        self.fc = nn.Linear(128, 2)

    def forward(self, audio, faces):
        a = self.asd.forward_audio_frontend(audio)
        v = self.asd.forward_visual_frontend(faces)
        x = self.asd.detector(self.asd.fusion(a, v))
        return self.fc(x)[..., 1]


def main(repo: str, out: str) -> None:
    sys.path.insert(0, repo)
    from model.Model import ASD_Model

    net = Exported(ASD_Model()).eval()
    # The audio branch applies a 3D pool to a 4D tensor, which ONNX rejects. This is the same operation in 2D.
    for name in ("pool1", "pool2"):
        setattr(net.asd.audioEncoder, name, nn.MaxPool2d((1, 3), stride=(1, 2), padding=(0, 1)))
    weights = torch.load(Path(repo) / "weight/finetuning_TalkSet.model", map_location="cpu")
    state = {}
    for name, value in weights.items():
        name = name.removeprefix("module.")
        if name.startswith("model."):
            state["asd." + name.removeprefix("model.")] = value
        elif name.startswith("lossAV.FC."):
            state["fc." + name.removeprefix("lossAV.FC.")] = value
    net.load_state_dict(state)

    audio, faces = torch.randn(1, 200, 13), torch.rand(1, 50, 112, 112) * 255
    torch.onnx.export(
        net,
        (audio, faces),
        out,
        opset_version=17,
        dynamo=False,
        input_names=["audio", "faces"],
        output_names=["speaking"],
        dynamic_axes={"audio": {0: "b", 1: "a"}, "faces": {0: "b", 1: "t"}, "speaking": {0: "b", 1: "t"}},
    )

    import onnxruntime as ort

    session = ort.InferenceSession(out, providers=["CPUExecutionProvider"])
    for frames in (25, 77):
        audio, faces = torch.randn(1, frames * 4, 13), torch.rand(1, frames, 112, 112) * 255
        got = session.run(None, {"audio": audio.numpy(), "faces": faces.numpy()})[0]
        worst = float(np.abs(got - net(audio, faces).detach().numpy()).max())
        print(f"{frames} frames: max difference from PyTorch {worst:.2e}")
        assert worst < 1e-3


if __name__ == "__main__":
    main(*sys.argv[1:])
