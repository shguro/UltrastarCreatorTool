# Karaoke video

> **Status:** Current · **Last updated:** 2026-12-04

1. Import the song in **Upload**. Extract the vocals if you want to use an instrumental or adjust the vocal level.
2. Prepare the final lyrics in **Lyrics**, then choose **Generate chart for editing**. Both export formats use the same AI generation.
3. Use the **Editor** to fix timing, syllables or line breaks. Opening **Export** from the editor saves pending changes first.
4. Choose **Karaoke video** in **Export**. Add a background under **Song Assets** and choose a lyric effect and audio mix. The default background is dark. A custom image uses the same 16:9 crop tool as the UltraStar background.
5. Use **Preview clip** to check up to 12 seconds around the start of the lyrics. Then choose **Render MP4** and save or download the full video.

The lyric effects are **Progressive fill by syllable**, **Highlight whole words**, **Bouncing dot + syllable fill**, and **Pitch glow + bouncing ball**. The lyrics fill progressively as the marker moves. The dot follows words by default and the pitch ball follows syllables, landing higher for higher notes. Both can follow words, syllables or individual notes. Individual notes include the pitch changes within a held syllable. Duets show a row for each singer.

Choose a **Color preset** from Standard, Rock, Neon, Sunset or High contrast. Rock uses black, red and white. **Automatic** picks a palette from the dominant colors in the selected background image and uses Standard with a solid background. Open **Colors and effect strength** to adjust any color from the selected preset. Editing a color switches to Custom. Pitch glow also offers separate low and high note colors. Effect strength controls the highlight contrast and how pronounced the bounce and glow are.

Open **Video layout** to choose the lyric position, text size and spacing to the next phrase. By default the next phrase appears just below the current one, up to three seconds before it starts. It can also stay visible alongside the current phrase or be hidden. Long phrases wrap at word boundaries. With **Keep full phrase visible** on, all its rows stay on screen as they are sung. Turn it off to display the active row only, or turn off **Wrap long lyrics** to fit the phrase on a single row.

The ball and dot fade between lyric rows and phrases by default. **Marker at line change** also offers an instant switch or a jump in an arc. Within the same row, the marker continues to bounce in time.

The default audio mix is **Original mix**. **Instrumental** uses the separated backing, and **Quieter vocals** adds the separated vocal track at an adjustable level, starting at 30%. **Manual mix** lets you set the instrumental and vocal levels independently from 0% to 100%. The final MP4 is 1920×1080 at 30 fps, with H.264 video and stereo AAC audio.

## Implementation

The video branch starts at export. `services/karaoke_video.py` reads the saved editor chart, converts beats to seconds with its BPM and GAP, and keeps phrase breaks and word spaces. In the editor, syllables within a word have no separating space. A space before or after a syllable marks a word boundary. Melisma continuations extend their syllable's time.

The renderer writes temporary ASS subtitles and burns them into the MP4 with FFmpeg. The short browser preview uses the same renderer, background and audio mix at 480p. The final file covers the duration of the selected mix's primary track. The project keeps its editable chart. The karaoke export saves a single MP4.

The FFmpeg build needs the `ass` filter (libass) and the `libx264` encoder. The FFmpeg packages used in the Windows and macOS release builds provide both. When developing locally, check with `ffmpeg -filters` and `ffmpeg -encoders` if rendering reports a missing filter or encoder.
