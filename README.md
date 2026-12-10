# myKodi

Maintenance tools for Kodi, in one add-on (*Add-ons → Program add-ons → myKodi*).

## Library
- **Videos in the sources not in the library**: walks the chosen video sources and lists the video files (and
  BluRay/DVD folders) that the library does not have, e.g. movies the scraper did not recognise. Each one can be
  played, its folder opened or added to the library, identified or ignored. Samples, trailers, extras, specials (`Specials`,
  `Season 0`) and theme videos (`theme.mp4`) are always skipped, and so can small files.
- **Identify** (on a video of that list): type the title (the name of the file comes filled in) and pick the movie or
  TV show among the results of IMDb (or TMDb, with an API key in the settings; with a TheTVDB API key, TheTVDB's TV
  shows are added), or type an IMDb / TMDb / TheTVDB id or link (`tt0133093`, `https://www.imdb.com/title/tt0133093/`,
  `https://www.themoviedb.org/movie/603`, `tmdb:tv:1396`, `https://thetvdb.com/series/81189`,
  `https://thetvdb.com/series/breaking-bad`, `tvdb:81189`). TheTVDB links are written as
  `https://thetvdb.com/?tab=series&id=N`, which both TV scrapers (TMDb and TheTVDB) read.
  An `.nfo` with that link is written next to the video (`movie.nfo` for a disc folder, `tvshow.nfo` in the show
  folder) and the folder is scanned: Kodi's scrapers use the link instead of guessing from the name.
- **Duplicate movies**: movies that are in the library more than once (same id, or same title and year).
- **Update / Clean the library**.
- **TV shows without an episode guide**: shows added from an XML `tvshow.nfo` without `<episodeguide>` have no
  guide in the library, so Kodi never finds their new episodes (and, having failed once, does not look at the folder
  again until it changes). The chosen shows get a guide made of their TMDb / TheTVDB / IMDb ids (both TV scrapers
  read it) and their folders are scanned again. Identify on an episode does the same for its show (and refreshes the
  show when it had been taken for another one); the old `tvshow.nfo` is kept as `tvshow.nfo.mykodi-orig`.
- The lists open in myKodi's own window: the whole width of the screen, no pictures, the name on the first line and
  the whole path on the second.

## Clean-up
- **Thumbnails**: cached thumbnail files no database entry uses, entries whose file is gone, and thumbnails not shown
  for a number of days (setting); you choose what to delete. Kodi's own API removes the database entries.
- **Downloaded add-on packages** (`addons/packages`).

## Subtitle timing (SRT, ASS/SSA)
From the context menu of a movie or an episode (**myKodi: subtitle timing**): the subtitle files next to the video
with its name are used (one is asked for when there are several).
- **Move by some seconds** (negative = earlier).
- **Sync with what is being said now** (while the video plays): the video pauses and you pick the line being said.
  Doing it again later in the video, with both points, also corrects the speed (subtitles that drift).
- The original stays next to the file (`.mykodi-orig`) and can be restored.

## Settings between Kodis
On one Kodi choose **Send**: tick each configuration file to send (Kodi settings, `favourites.xml`, `sources.xml`,
`advancedsettings.xml`, `passwords.xml`, keymaps...), whether to send the add-ons and/or their data (`addon_data`), and
then which add-ons. It is zipped and sent through `www.starmovies.org/api/kodisend`, and a code is shown. On the other
Kodi choose **Get** and type the code (it works once, for 30 minutes), then choose what to apply. What depends on the
device (screen, audio output, hardware decoding, network, ids such as myIPTV's `device_id`) is never applied, an add-on
folder that is a link (an add-on being developed) is never replaced, and the files replaced are kept in a backup
folder in the add-on's data.

## Errors in Kodi's log
The errors of `kodi.log` with the lines after them (tracebacks).
