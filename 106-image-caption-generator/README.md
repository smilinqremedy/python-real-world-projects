# Project 106: AI-Powered Image Caption Generator

An image validation, preprocessing, caption generation, human-in-the-loop editing, and caption export system supporting JPEG and PNG images.

---

## How Image Encoders and Language Decoders Work (Beginner Guide)

Modern image-captioning models (such as **BLIP** or **ViT-GPT2**) combine two neural networks:

1. **Image Encoder (Vision Backbone — e.g., Vision Transformer / CNN)**:
   - Takes raw pixels (resized, e.g., $224 \times 224$ RGB) and splits the image into patches or convolutional feature maps.
   - Outputs a compact sequence of numerical vectors ("visual embeddings") capturing shapes, colors, textures, and spatial relationships.
2. **Language Decoder (Autoregressive Transformer)**:
   - Reads the visual embeddings via cross-attention and predicts the caption **one word/token at a time** (e.g., `"a"` $\rightarrow$ `"blue"` $\rightarrow$ `"car"` $\rightarrow$ `"parked"` $\rightarrow$ `<end>`).
3. **Offline Grounded Fallback**:
   - When `ENABLE_HF_CAPTIONING=1` and `transformers`/`torch` are installed, the app uses `Salesforce/blip-image-captioning-base`.
   - When running offline without model weights, the fallback inspects strictly observable image statistics (dimensions, orientation, brightness, contrast, color balance, edge density) and never fabricates unseen objects.

---

## Accuracy & Hallucination Limitations
> **Important:** Automated image captioners can **omit relevant objects, misread spatial relationships, or misinterpret ambiguous scenes**. Always review and edit generated captions before publishing accessibility alt-text or relying on them in critical workflows.

---

## Running the Project
```bash
cd 106-image-caption-generator
python3 main.py --image path/to/photo.jpg
streamlit run app.py
python3 -m unittest discover -s . -p "test_*.py" -v
```
