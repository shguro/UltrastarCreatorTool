# Karaoke video

> **Status:** Current · **Last updated:** 2026-12-04

1. Import the song in **Upload** and extract the vocals. The separation produces the instrumental track used in the video.
2. Prepare the final lyrics in **Lyrics**, then choose **Generate chart for editing**. Both export formats use the same AI generation.
3. Use the **Editor** to fix timing, syllables or line breaks. Opening **Export** from the editor saves pending changes first.
4. Choose **Karaoke video** in **Export**. Add a background under **Song Assets** and choose a lyric effect. The default background is dark. A custom image uses the same 16:9 crop tool as the UltraStar background.
5. Choose **Render MP4**, preview the result and save or download the video. A change to the editor timing, the instrumental or the selected background calls for a new render.

The lyric effects are **Progressive fill by syllable**, **Highlight whole words**, and **Bouncing dot above each word**. The next phrase appears below the current one when its start is close. Duets show a row for each singer. The video format is 1920×1080 at 30 fps, with H.264 video and stereo AAC audio.

## Implementation

The video branch starts at export. `services/karaoke_video.py` reads the saved editor chart, converts beats to seconds with its BPM and GAP, and keeps phrase breaks and word spaces. In the editor, syllables within a word have no separating space. A space before or after a syllable marks a word boundary. Melisma continuations extend their syllable's time.

The renderer writes temporary ASS subtitles and burns them into the MP4 with FFmpeg. It uses the separated instrumental and covers the full duration of that audio. The project keeps its editable chart. The karaoke export saves a single MP4.

The FFmpeg build needs the `ass` filter (libass) and the `libx264` encoder. The FFmpeg packages used in the Windows and macOS release builds provide both. When developing locally, check with `ffmpeg -filters` and `ffmpeg -encoders` if rendering reports a missing filter or encoder.
