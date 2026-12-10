# Karaoke video

> **Status:** Current · **Last updated:** 2026-12-04

1. Import the song in **Upload**. Extract the vocals if you want to use an instrumental or adjust the vocal level.
2. Prepare the final lyrics in **Lyrics**, then choose **Generate chart for editing**. Both export formats use the same AI generation.
3. Use the **Editor** to fix timing, syllables or line breaks. Opening **Export** from the editor saves pending changes first.
4. Choose **Karaoke video** in **Export**. Add a background under **Song Assets** and choose a lyric effect and audio mix. The default background is dark. A custom image uses the same 16:9 crop tool as the UltraStar background.
5. Use **Preview clip** to check up to 12 seconds. Set a start time under **Preview position and screen size**, pick **Preview this line** in the lyric list, or open **Video preview** at the editor playhead. The same panel can show the clip at phone width with a safe area guide.
6. Choose **Render MP4** to save the primary video. If you request more audio mixes or companion files, the export also makes a downloadable ZIP.

## Automatic video and local network access

Open **Automatic Karaoke Video** on the home screen. Enter a YouTube link or select an audio file, then choose a saved
video preset and an optional JPG, PNG or WebP background. You can also choose the singing language or let the app detect
it. You can override the audio mix, colors and lyric effect for the current video. The standard option uses the
instrumental. The backend imports the audio and separates it with Mel-Band RoFormer. It uses matching uploader subtitles
when available, then looks up the recommended LRCLIB match using the artist and title. Transcription supplies the text
when neither source has a suitable match. The app generates a chart and renders the MP4 without further input. It keeps
processing when the browser closes. Return to the same page in the same browser to see the result and
download it. A completed download remains available after the backend restarts. The generated song is also available
in the desktop app's projects.

For a repo instance on Windows, build the frontend and start the backend with the computer's LAN IPv4 address.

```powershell
Push-Location frontend
npm run build
Pop-Location
$env:ULTRASTAR_LAN_HOST = '192.168.1.25'
.\.venv\Scripts\python.exe backend/main.py
```

Open `http://192.168.1.25:8001/` on a phone on the same local network, substituting the computer's address. The LAN
listener serves the automatic video page and its job API. The full editor API listens on loopback.

## Saved presets

Open **Saved video presets**, enter a name and choose **Save as new**. Select a saved preset on another song to apply it, or use **Update preset** to save your latest settings. Presets store the effect, palette, strength, layout, background preference, mix levels, additional versions and files, singing cues, duet presentation and title card branding. They are shared between songs in the same app installation. The chosen background and cover come from each song's assets. Manual line breaks, section markers and preview position belong to the song or preview.

The lyric effects are **Progressive fill by syllable**, **Highlight whole words**, **Bouncing dot + syllable fill**, and **Pitch glow + bouncing ball**. The lyrics fill progressively as the marker moves. The dot follows words by default and the pitch ball follows syllables, landing higher for higher notes. Both can follow words, syllables or individual notes. Individual notes include the pitch changes within a held syllable. Duets show a row for each singer.

Choose a **Color preset** from Standard, Rock, Neon, Sunset or High contrast. Rock uses black, red and white. **Automatic** picks a palette from the dominant colors in the selected background image and uses Standard with a solid background. Open **Colors and effect strength** to adjust any color from the selected preset. Editing a color switches to Custom. Pitch glow also offers separate low and high note colors. Effect strength controls the highlight contrast and how pronounced the bounce and glow are.

Open **Video layout** to choose the lyric position, text size, word spacing and distance to the next phrase. **Word spacing** ranges from 40% to 180% and applies to the current and upcoming lyrics. The ball and dot follow the adjusted positions. By default the next phrase appears just below the current one, up to three seconds before it starts. It can also stay visible alongside the current phrase or be hidden. Long phrases wrap at word boundaries. With **Keep full phrase visible** on, all its rows stay on screen as they are sung. Turn it off to display the active row only, or turn off **Wrap long lyrics** to fit the phrase on a single row.

The ball and dot fade between lyric rows and phrases by default. **Marker at line change** also offers an instant switch or a jump in an arc. Within the same row, the marker continues to bounce in time.

## Singing cues and video-only lyric editing

In **Singing cues and section styles**, turn on a three-dot count-in before the first lyric and after long pauses. **Countdown size** adjusts both the dots and the title card's numeric countdown. You can also show a pitch guide before singing, or let the next lyric line slide upward. Instrumental breaks can show a label or an animated progress bar. You can set the minimum pause length and give choruses their own accent, text size and effect strength.

Open **Video lyric edits** at the editor playhead or **Video-only lyric edits and sections** in Export. Select a saved lyric line by time and click a word to begin a new video row at that point. Set up to two breaks per line. Mark a verse, chorus or bridge to start a new section at that line. Use **Following an instrumental break** on the first lyric after a break to give the preceding pause a label. Section labels also become chapter titles. **Show chapter timestamps** in Export gives you the text to copy, including a starting chapter at 00:00. Video-only annotations stay tied to the same lyric text when you retime it. If you change the words of an annotated line, add the annotation again on the changed line.

Duet projects can show both singers on separate rows, swap their positions, or focus the video on one singer. Names and per-singer colors are optional. Singer selection affects the lyrics and subtitles. The selected mix supplies the audio.

## Readability, branding and companion files

Adjust the song image's dimming or turn on a gradient around the lyrics. The title card can use the song's cover, appear for a set duration within the instrumental opening or be turned off. While the card is visible, the countdown shows the seconds to the first sung line. This can be turned off separately. Add a channel name and logo, and optionally append a short credits card.

Under **Additional video versions and files**, select multiple available mixes and optional companion files. The ZIP can include a 1280×720 JPEG thumbnail using the current palette and branding, a timed SRT with both singers when applicable, and a chapter text file. Add section markers for meaningful chapters.

The default audio mix is **Original mix**. **Instrumental** uses the separated backing, and **Quieter vocals** adds the separated vocal track at an adjustable level, starting at 30%. **Manual mix** lets you set the instrumental and vocal levels independently from 0% to 100%. The final MP4 is 1920×1080 at 30 fps, with H.264 video and stereo AAC audio.

## Implementation

The video branch starts at export. `services/karaoke_video.py` reads the saved editor chart, converts beats to seconds with its BPM and GAP, and keeps phrase breaks and word spaces. In the editor, syllables within a word have no separating space. A space before or after a syllable marks a word boundary. Melisma continuations extend their syllable's time.

The renderer writes temporary ASS subtitles and burns them into the MP4 with FFmpeg. FFmpeg decodes the static background once and reuses the frame for the duration of the video. The short browser preview uses the same renderer, background and audio mix at 480p. The final file covers the duration of the selected mix's primary track and any optional outro. Song-specific video annotations live in the session. Reusable presets live in `karaoke-presets.json` in the app data directory.

When exporting several mixes together, mixes with the same backing-track duration share one encoded video stream. Each MP4 gets its own selected audio mix. Tracks of different lengths receive separate renders so the lyrics and outro follow each track's duration.

The FFmpeg build needs the `ass` filter (libass) and the `libx264` encoder. The FFmpeg packages used in the Windows and macOS release builds provide both. When developing locally, check with `ffmpeg -filters` and `ffmpeg -encoders` if rendering reports a missing filter or encoder.
