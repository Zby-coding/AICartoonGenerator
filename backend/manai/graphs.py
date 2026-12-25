"""ComfyUI API 图。所有节点都是内置节点，两个图像阶段使用同一个 klein 模型。"""
import re

STAGES = ("character", "board", "video")
STYLES = {
    "film": "真人电影短剧，真实自然的皮肤纹理和光影，细腻的服饰材质",
    "anime": "二维日系动画，清晰稳定的线条，手绘背景，赛璐璐上色",
}
FPS, FRAMES = 24, 120
MODELS = {
    "image": "flux-2-klein-4b-fp8.safetensors",
    "image_clip": "qwen_3_4b.safetensors",
    "image_vae": "flux2-vae.safetensors",
    "video": "wan2.2_ti2v_5B_fp16.safetensors",
    "video_clip": "umt5_xxl_fp8_e4m3fn_scaled.safetensors",
    "video_vae": "wan2.2_vae.safetensors",
}


def settings(story, style, seed, *, width=640, height=352, steps=20,
             character="", motion=""):
    story = story.strip()
    if not story or style not in STYLES:
        raise ValueError("请提供剧情，并选择 film 或 anime")
    if not 0 <= seed < 2**63 or not 1 <= steps <= 100:
        raise ValueError("种子应为非负 63 位整数，视频采样步数范围 1–100")
    if any(n % 32 or not 256 <= n <= 1280 for n in (width, height)):
        raise ValueError("宽高须为 256–1280 的 32 倍数")
    return dict(story=story, style=style, seed=seed, width=width, height=height,
                steps=steps, character=character.strip(), motion=motion.strip(),
                models=MODELS.copy())


def prompts(spec):
    style = STYLES[spec["style"]]
    subject = spec["character"] or "剧情中的第一主角"
    scene = spec["story"]
    movement = spec["motion"] or "主体按剧情自然行动，镜头平稳，动作连续，结尾短暂停留"
    return {
        "character": (
            f"{style}。为{subject}制作单人定妆照。剧情背景为{scene}。"
            "只画主角本人，中性背景，正面略侧身，面部、发型与服装清晰，半身构图。"
            "无文字，无分栏，单张画面。"
        ),
        "board": (
            f"{style}。保留参考图中{subject}的脸型、年龄、发型、服装和配色，"
            f"将主角置入下面剧情的起始瞬间。{scene}。"
            "画一幅完整的分镜首帧，体现环境、道具与视线方向，不要拼图、文字或字幕。"
        ),
        "video": f"{style}。{scene}。{movement}。保持角色外貌、服饰和环境一致，一个连续镜头。",
    }


def node(kind, **inputs):
    return {"class_type": kind, "inputs": inputs}


def studio_prompt(spec, stage):
    """The portrait defines the actor, while the shot list controls who is in frame."""
    style = ("Live action cinematic photograph, real location, natural skin texture, "
             "realistic fabrics, shot on 35mm film, cinematic lighting."
             if spec["style"] == "film" else
             "High-end hand drawn 2D anime film still, crisp fine ink outlines, "
             "delicate cel shading, luminous painted backgrounds, cinematic lighting.")
    subject = spec["character"]
    if stage == "character":
        return (f"{style} Single waist-up casting portrait, three-quarter view, neutral pale gray "
                f"studio backdrop, face and hair ornaments clearly visible. {subject}。"
                "纯色背景，单人定妆照，只展示人物半身，双手自然垂在画外。无道具，无文字。")
    cue = spec["cue"]
    cuffs = "，".join(part for part in re.split("[，。；,;]", subject)
                     if any(word in part for word in ("袖", "衣", "衫", "袍", "轻纱", "外套")))
    direction = {
        "actor": f"Keep the exact face, hairstyle, clothing and accessories of the first reference. {subject}。",
        "back": f"Wide rear view, one small figure walking away from camera. Only the back is visible. "
                "Camera directly behind the walking figure at eye level. The walkway under the feet "
                "fills the lower foreground. Both edges converge towards the vanishing point ahead. "
                f"Use the first reference for costume and hair only. {subject}。背对镜头，人物全身远景。",
        "hands": "First person POV. Overhead macro shot, looking straight down at the object between "
                 f"two hands entering from the bottom corners. 俯视，画面中只出现双手、袖口和物件。袖口：{cuffs}。",
        "none": "Uninhabited scene. No people, no figures, no hands. 空镜，画面中没有人物。",
    }[cue["presence"]]
    if spec.get("visual"):
        direction += (" Reuse the object design from the other image in the new shot."
                      if cue["prop"] else " Match the architecture and landscape of the other image.")
    scene, prop = cue["scene"], cue["prop"]
    if cue["presence"] == "back" and "拱桥" in scene and "桥" in spec["story"]:
        # The arch is below the camera on the walkway, unlike in a side view.
        scene = scene.replace("拱桥", "桥上的宽阔石板路，完整连续的路面占据画面整个下半幅")
        direction += (" Change the viewpoint to ON TOP of the bridge, centered one-point perspective, "
                      "a single uninterrupted stone road going up to the horizon. "
                      "Balustrades on either side of the road, seen from between them.")
    if "纸鹤" in prop:
        if "一只" in prop:
            direction += " Exactly ONE solitary paper crane, centered in the frame."
        direction += (" The origami paper crane is a classic Japanese orizuru in side view, with "
                      "a distinct long narrow upright folded neck and downturned pointed beak, "
                      "two wide angular outstretched paper wings and a long thin tail.")
        if "悬空" in prop:
            prop = prop.replace("悬空", "自由飞翔")
            direction += " It flies freely in the open air, distant from any support."
    return (f"{style} {direction} {spec['story']}。以出镜要求和以下设定为准。场景：{scene}。"
            f"{'道具：'+prop+'。' if prop else ''}"
            "Single borderless image, no text, no subtitles, no lettering.")


def make_graph(spec, stage, seed, image=None, prefix="manai/shot"):
    if stage not in STAGES or (not image and (stage == "video" or
            (stage == "board" and "cue" not in spec))):
        raise ValueError("该阶段需要上一阶段的图片")
    video = stage == "video"
    model = "video" if video else "image"
    models = spec["models"]
    w, h = (640, 640) if stage == "character" else (spec["width"], spec["height"])
    g = {
        "model": node("UNETLoader", unet_name=models[model], weight_dtype="default"),
        "clip": node("CLIPLoader", clip_name=models[model + "_clip"],
                     type="wan" if video else "flux2", device="default"),
        "vae": node("VAELoader", vae_name=models[model + "_vae"]),
        "text": node("CLIPTextEncode", clip=["clip", 0], text=prompts(spec)[stage]),
    }
    if (stage == "character" and spec.get("portrait")) or (stage == "board" and "cue" in spec):
        g["text"]["inputs"]["text"] = studio_prompt(spec, stage)
    if stage != "character" and image:
        g["load"] = node("LoadImage", image=image)
    if video:
        g.update({
            "latent": node("Wan22ImageToVideoLatent", vae=["vae", 0],
                           width=w, height=h, length=FRAMES + 1, batch_size=1,
                           start_image=["load", 0]),
            "negative": node("CLIPTextEncode", clip=["clip", 0],
                             text="字幕，水印，静止画面，过度曝光，画面闪烁，脸部变形，多余肢体，突兀切镜"),
            "shift": node("ModelSamplingSD3", model=["model", 0], shift=5.0),
            "sample": node("KSampler", model=["shift", 0], positive=["text", 0],
                           negative=["negative", 0], seed=seed, steps=spec["steps"],
                           cfg=5.0, sampler_name="uni_pc", scheduler="simple",
                           latent_image=["latent", 0], denoise=1.0),
            "decode": node("VAEDecodeTiled", samples=["sample", 0], vae=["vae", 0],
                           tile_size=256, overlap=64, temporal_size=32, temporal_overlap=8),
            # Wan 的时序压缩要求 4 n + 1。由模型生成 121 帧，再交给封装器前截取 120 帧。
            "trim": node("ImageFromBatch", image=["decode", 0], batch_index=0,
                         length=FRAMES),
        })
    else:
        cond = ["text", 0]
        if stage == "board" and image:
            g["encode"] = node("VAEEncode", pixels=["load", 0], vae=["vae", 0])
            g["reference"] = node("ReferenceLatent", conditioning=cond, latent=["encode", 0])
            cond = ["reference", 0]
        if stage == "board" and spec.get("visual"):
            g["visual"] = node("LoadImage", image=spec["visual"])
            # Retain prop detail. A reverse angle needs room to change the layout of the scene.
            reverse = spec.get("cue", {}).get("presence") == "back" and not spec["cue"]["prop"]
            g["resize"] = node("ImageScaleBy", image=["visual", 0], upscale_method="area",
                               scale_by=0.3125 if reverse else 0.625)
            g["context"] = node("VAEEncode", pixels=["resize", 0], vae=["vae", 0])
            g["match"] = node("ReferenceLatent", conditioning=cond, latent=["context", 0])
            cond = ["match", 0]
        # 蒸馏版四步、CFG=1，BasicGuider 只需正向条件。
        g.update({
            "latent": node("EmptyFlux2LatentImage", width=w, height=h, batch_size=1),
            "guide": node("BasicGuider", model=["model", 0], conditioning=cond),
            "noise": node("RandomNoise", noise_seed=seed),
            "sampler": node("KSamplerSelect", sampler_name="euler"),
            "sigmas": node("Flux2Scheduler", steps=4, width=w, height=h),
            "sample": node("SamplerCustomAdvanced", noise=["noise", 0],
                           guider=["guide", 0], sampler=["sampler", 0],
                           sigmas=["sigmas", 0], latent_image=["latent", 0]),
            "decode": node("VAEDecode", samples=["sample", 0], vae=["vae", 0]),
        })
    g["save"] = node("SaveImage", images=["trim" if video else "decode", 0],
                     filename_prefix=prefix)
    return g
