# myKodi

Maintenance tools for Kodi, in one add-on (*Add-ons → Program add-ons → myKodi*).

## Library
- **Videos in the sources not in the library**: walks the chosen video sources and lists the video files (and
  BluRay/DVD folders) that the library does not have, e.g. movies the scraper did not recognise. Each one can be
  played, its folder opened or added to the library, identified or ignored. Samples, trailers, extras, specials (`Specials`,
  `Season 0`) and theme videos (`theme.mp4`) are always skipped, and so can small files.
- **Videos in the library not in the sources**: movies, episodes and TV shows of the library whose file is gone, or that
  are in a folder that is no longer a source. They can be removed from the library, all or some; no file is deleted. The
  videos of a source that is off are not checked, and everything is looked at again before removing.
  Those whose file is gone also leave on their own, a minute after Kodi starts and after each scan (setting, on by default),
  as Kodi itself only adds: nothing is removed while the source is off, more than a tenth of the library only gives a warning,
  and what was watched goes to the same title in its new place.
- **Identify** (on a video of the first list): type the title (the name of the file comes filled in) and pick the movie or
  TV show among the results of IMDb (or TMDb, with an API key in the settings; with a TheTVDB API key, TheTVDB's TV
  shows are added), or type an IMDb / TMDb / TheTVDB id or link (`tt0133093`, `https://www.imdb.com/title/tt0133093/`,
  `https://www.themoviedb.org/movie/603`, `tmdb:tv:1396`, `https://thetvdb.com/series/81189`,
  `https://thetvdb.com/series/breaking-bad`, `tvdb:81189`). TheTVDB links are written as
  `https://thetvdb.com/?tab=series&id=N`, which both TV scrapers (TMDb and TheTVDB) read.
  An `.nfo` with that link is written next to the video (`movie.nfo` for a disc folder, `tvshow.nfo` in the show
  folder) and the folder is scanned: Kodi's scrapers use the link instead of guessing from the name.
- **Duplicate movies**: movies that are in the library more than once (same id, or same title and year). Each one
  can be played, its folder opened, removed from the library (the file stays) or, with the Clean Remove add-on, deleted.
- **Movies taken for another one**: movies whose title or year in Kodi do not match the name of their folder or file
  (*Road, The (2009)* in the library as *College Road Trip*), the most doubtful first. Each item has the folder, the path, what
  the library has and what TMDb (or IMDb, without a key) has for that name, with the ids of both. Take the proposed one,
  choose another (same search as Identify, only movies), see the StarMovies page of both (with
  the Star Movies add-on), play it, or say that it is right (not listed again while it keeps that id). The old `.nfo` is
  put aside and Kodi gets the movie again from its link (an `.nfo` that is there only meanwhile). Then all that the folder had of the wrong movie (`.nfo`, pictures,
  `.actors`, trailers) is deleted, never the video or the subtitles, and the new pictures are saved there; the list of
  what goes is shown before. If Kodi does not get the movie nothing is deleted (the old files are kept as
  `.mykodi-orig`). With the Clean Remove add-on, the movie can also be deleted from this list. Two movies with the same name and year cannot be told apart: for those, the same is in the
  context menu of any movie (**myKodi: choose the right movie**). When the folder or the files do not have the title and the
  year of the movie, it offers to rename them, and the movie keeps its watched state, resume point and date added.
- **Differences between Kodi and StarMovies** (with the Star Movies add-on, 7.3.0 or later): titles that only one of them has;
  two movies with the same name and year, where the length of the file tells which one is wrong; and files whose length is far
  from the one of their movie. Each line has the title, id, director and length on both sides. Correct the movie in Kodi, remove
  the title from the StarMovies library or put it there, see both pages, or say that it is right. The path of the file is shown.
- What was ignored or said to be right in these lists can be shown again, in grey at the end of the list, and each one can be
  put back on its own; the others stay as they were.
- **Update / Clean the library**.
- **Identify** on an episode of a TV show that is already in the library gets the show again from the scraper; the old `tvshow.nfo`
  is kept as `tvshow.nfo.mykodi-orig`.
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
The menu has two sections: *Centralised settings* and *One to one, with a code*.

### One to one, with a code
On one Kodi choose **Send**: tick each configuration file to send (Kodi settings, `favourites.xml`, `sources.xml`,
`advancedsettings.xml`, `passwords.xml`, keymaps...), whether to send the add-ons and/or their data (`addon_data`), and
then which add-ons. It is zipped and sent through `www.starmovies.org/api/kodisend`, and a code is shown. On the other
Kodi choose **Get** and type the code (it works once, for 30 minutes), then choose what to apply. What depends on the
device (screen, audio output, hardware decoding, network, ids such as myIPTV's `device_id`) is never applied, an add-on
folder that is a link (an add-on being developed) is never replaced, and the files replaced are kept in a backup
folder in the add-on's data.

### Centralised settings
The same without codes: in the settings of myKodi of each Kodi, choose the same folder of the network, one only for this (*Central settings* > *Settings folder*).
- In **one** of them turn on *This Kodi is the reference*. *Settings between Kodis* > **Copy the add-ons and settings of this Kodi
  to the central folder** copies what changed since the last time: add-ons installed, updated or removed, the settings of Kodi and
  of the add-ons, the configuration files and the keymaps. When the folder has the ones of another Kodi, it asks before replacing them.
  Nothing runs on its own: Kodi does not tell add-ons about these changes.
- In the others, *Settings between Kodis* > **Get the add-ons and settings of the central folder** shows only what is different,
  to choose what to apply. Nothing changes there without asking, a newer add-on is not replaced by an older one, and an add-on
  removed from the reference stays.
- Of the data of the add-ons only the settings go (and the menus of the skin). `passwords.xml` never goes. Add-ons made for each
  kind of device (`inputstream.adaptive`, for instance) are not copied: Kodi installs them from its repositories.
- Files of an add-on changed by hand (of a skin, for instance): put them in the central folder, in a folder with the id of the add-on
  and the same path (`skin.name/1080i/View.xml`). The others get them over the ones of the add-on, also when it has the same version,
  and the ones replaced are kept in the backup folder. If the add-on is updated later, get them again.
- The settings have keys and passwords as they are: only who may see them should be able to open the folder.

## Errors in Kodi's log
The errors of `kodi.log` with the lines after them (tracebacks).
