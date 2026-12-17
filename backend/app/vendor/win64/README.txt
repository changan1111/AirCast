fribidi-0.dll  -  GNU FriBiDi 1.0.18 (64-bit Windows build from conda-forge), licence: LGPL-2.1+ (see FRIBIDI_COPYING.txt).

Why it is here: Pillow's Raqm text engine needs FriBiDi, and the Windows Pillow wheel does not include it. Without it, Pillow silently
falls back to basic layout, which cannot build Tamil vowel signs (ோ ொ ௌ ெ ே ை ு ூ ...): they show as dotted circles or go missing.
app/__init__.py adds this folder to the DLL search path on Windows before Pillow is imported. Nothing to install.
To check, in the venv:  python -c "from PIL import features; print(features.check('raqm'))"   (must print True)
