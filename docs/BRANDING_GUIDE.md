# Branding guide (admins and editors)

## For admins
1. **Logo**: PNG with transparent background, at least 400 px wide; it is scaled to a % of the frame width (default 12 %).
2. **Intro / outro**: MP4 or MOV, 0.5-30 s. Upload **separate 16:9 and 9:16 versions**; a 16:9 clip is never stretched into a vertical export (if you assign it there it is letterboxed). Clips without audio get silence. Frame rate is converted to the clip's rate.
3. **Template**: pick the logo and position, intro/outro per format, and the lower-third style (timing, position, colours, size). Use **Preview** (16:9 and 9:16) on a real recording frame and a real headline.
4. Keep important graphics out of the **platform UI zones** in 9:16 (bottom ~15 %, top ~8 %); vertical lower-thirds are already lifted by `vertical_extra_bottom_pct`.
5. Editing a template creates a new version; **past exports keep the version they were rendered with.**

## For editors
* Branding is optional: choose *No branding* any time. The lower-third text is typed per export (Tamil and English can be mixed; long text wraps to 3 lines; 160 characters max).
* The clip's frames are never altered by branding: the first/last clip frame are still checked against the source.
* After the export is ready: watch it, choose a thumbnail, write the title/description, tick the checklist and submit. The approver (social media team) decides; any later edit sends it back to draft.
