# Changelog

Notable changes to Penultimate. Versions follow [semantic versioning](https://semver.org),
loosely — while the app is pre-1.0, the minor number moves when a release adds
features and the patch number when it only fixes them.

Formal version tracking starts at 0.3.0. Earlier entries are reconstructed from
the git history and are summaries rather than complete lists.

## [Unreleased]

## [0.38.0] — 2027-01-01

The Android app was tested on a Pixel 7 only.

### Added

- Android app: a week view of the schedule. Monday to Sunday side by side, where events are added, moved and opened as in the day view. Tap a day's name to see that day on its own. The schedule opens in the view you used last.

### Changed

- Reminders of events can come any time before, up to 30 days: type it under Settings ▸ Features, such as 45 min, 2 hours or 1 day. One that comes on an earlier day says which day the event is on.
- Android app: how long before an event you are reminded is now any number of minutes, hours or days, up to 30 days.

### Fixed

- Reminders of events that already came are no longer repeated when Penultimate is opened again.
- The previews on the Start page follow the pages: one that syncs in, or that an assistant writes, is drawn again at once, also while the Start page is open.
- A change syncs half a minute after you make it. Before, it was half a minute after the next autosave, which could take a minute longer. Sync now takes along what isn't saved yet.
- To-dos, events, restored versions and pages an assistant wrote also sync after half a minute, instead of at the next interval.
- Opening another notebook during a sync syncs that one too.
- Android app: a change made just before you leave the app, or ticked off on the home screen, is synced by Android itself, so it goes out even if the app is closed right after. Without a connection it goes out once there is one.
- On the computer and on Android:
  - A page changed on another device while a long sync is running is no longer overwritten or deleted by it.
  - A change goes out after two minutes at the latest if you write without a pause.
  - A change whose sync failed, or was held back on a metered connection, is tried again soon instead of at the next interval.
  - One file that the drive refuses, or that is renamed while syncing, no longer keeps the files after it from syncing.
  - Stop syncing during a sync stays stopped.

## [0.37.1] — 2026-12-31

The computer app is the same as in 0.37.0. The Android app was tested on a Pixel 7 only.

### Added

- Android app: reminders. A notification before each event you added to the schedule, also with the app closed; tapping it opens that day. Once a day, at a time you choose, one can remind you of to-dos that have been on your list for over a week. Each has its own switch under Settings ▸ Notifications.
- Android app: a notification when a page was changed on two devices and sync can't put the changes together. Tapping it shows both versions.
- Android app: the graph. The button beside the magnifying glass on Home shows your sections, pages and tags and the links between them. Tap a dot to light up what it is connected to and open it, drag one to move it, and pinch to zoom.
- Android app: share a page as a PDF, under ⋯ on an open page or by holding the page in its section.
- Android app: Find in page, under ⋯ on an open page. Search can also look in one section only.
- Android app: put sections in order by holding and dragging them. To move or delete several pages at once, hold a page and choose Select.
- Android app: a Scan tile for Quick Settings that opens the camera.

### Changed

- Android app: changes that sync in while you write on the same page go in beside yours, instead of leaving two versions to pick from.

### Fixed

- Android app: 2D and 3D axes placed on a computer show all their arms. Only the first two were drawn.

## [0.37.0] — 2026-12-31

Tested on Fedora 45 only.

### Added

- A new notebook opens on two example pages: "Write and draw", and "Sums, pictures and links". Labels in your accent colour say what to try, such as writing on a line, typing in a box or editing a formula as LaTeX, and each goes away once you have done it. Tapping a label picks up the tool for it, or makes the button it is about glow. At the end, a ring shows where the Guide is, then your own first page. When you no longer need them, right-click Basics and More in the sidebar and choose Delete Section….
- After setup, the app opens with the logo's dots finding their places, and then the first page fades in. Press anywhere to go straight to it.
- If you chose voice typing or handwriting search in setup, the app shows you once where their download is: the lights at the top right.
- The Guide (F1) has a page to practise on. Pick a feature from the list and try it right there: snap a shape, fill in a table, highlight a PDF. Nothing you do there is saved. Features that are part of the window have a picture, and a button that opens them.
- Settings ▸ Help & About ▸ Example pages adds the two pages to the notebook you have open.
- Type `@` in a text box to link to a page. A list of pages opens under the caret; keep typing to narrow it, or pick "New page" to add one. `[[` still works.
- Rest the pointer on a link to see the top of the page it leads to.
- Inserting a PDF lets you choose which pages, such as 1-3, 5. This takes the place of "Only first page".
- + ▸ Figure has ten more shapes: rectangle, circle, triangle, right triangle, rhombus, star, cube, cylinder, cone and sphere.
- The arrow beside + Page starts a page from a template, or a plain one. Edit, at the end of a row, opens that template.
- A template can be edited. It opens like a page, with a panel beside it for its name, paper and sections. Changes are saved as you make them.
- A template's title can have parts that change with each page: the date, weekday, week, section, page number, or a blank to type in. Click one to choose how it is written. Ready-Made Titles has a few to start from, such as "Homework from 4 Jan".
- Templates can have hints: grey words that go away when you write there, and are not printed.
- A new page offers your templates along the bottom, and picking one fills in that page. Until you have used one, a line above them says what templates are for. It goes away when you start writing. This is only in sections without a template of their own, and Settings ▸ Features turns it off.
- + ▸ Template puts a template on the page you are on. An empty page takes on its paper and title too; on a page with notes, you choose where it goes.
- A template can start by itself: before, at the start of or after an event, after the last event of the day, or on a day and time you pick. It can also follow your pages: some days after a new one, after every few, or when nothing has been written for a while. It makes a new page or adds to a page you have. It either waits under "Ready to start" on the Start page, or does it straight away. Set it up under All Templates… ▸ Automatic.
- All your page templates in one place, with a preview of each and the sections that use it. Open it from the arrow beside + Page, with Ctrl+K, or from Settings ▸ Features.
- Templates, on the New page button of the Start page, starts one from a template.
- Reminders: a notification before each event you added to the schedule, while the app is open. Clicking it opens that day. Turn it on under Settings ▸ Features, and choose how long before.
- One notification a day can remind you of to-dos that have been on your list for over a week, at any time you choose. It is off until you turn it on under Settings ▸ Features.
- A notification tells you when a page was changed on two devices and sync can't put the changes together. Clicking it opens the page with both versions. Settings ▸ Features turns it off.
- Ctrl+K can save the open page as a template.
- An assistant connected over MCP can place these figures on a page (`add_figure`).
- An assistant connected over MCP can read the equations on a page, as LaTeX. They used to be left out.
- An assistant connected over MCP can read the tables on a page cell by cell, and write into the blank cells (`fill_table`).

### Changed

- The Guide and hints show your own keyboard shortcuts if you changed them.
- Right-clicking a misspelled word offers spellings straight away. You no longer have to click into the text first.
- The group headings in Settings, such as Notifications or AI Studio, are larger and bolder.
- A link to a page in a text box is a small labelled chip instead of `[[Page title]]`. It keeps leading to its page after a rename and shows the new title. Links already in your notes change the first time you open their page, if the page they name exists.
- A link is opened when you let go of the mouse button. Dragging one moves its text box, and there is always room beside a link that is alone in its box to click and edit the text. Right-click a link to open or remove it.
- The caret steps over a link as one character, and Backspace removes it whole.
- `#tags` in text boxes have a light background.
- Tags and links under a page title are one plain line, without outlines and dashed circles.
- Saving a page as a template takes one click. A card then lets you rename it, keep the handwriting, edit it or undo. A date in the title becomes one that changes with each page.
- Templates are renamed, duplicated and removed under All Templates…, instead of in the menu of a page.
- A removed template goes to the trash and is kept as long as deleted pages. Recently Removed, under All Templates…, brings it back with its sections and the times it started by itself.
- Recently Deleted is always at the bottom of the sidebar, also when it is empty, and Ctrl+K finds it by that name.
- Buttons that delete or remove something are a plain red, which no longer looks like the clay accent.
- On a published site, links between pages work. A link to a page that isn't published is plain text.

### Removed

- The First steps card and its ring on the toolbar. The example pages take their place.
- The card that played a demonstration over your page. You try features in the Guide instead.

### Fixed

- The bar beside text that appears on an open page has an icon: a spark if an assistant wrote it, two arrows if it came with sync. Both used to look the same.
- Menus no longer run off the bottom of the screen on scaled displays.
- An assistant that clears or rewrites text in a table no longer removes cells from it.
- What an assistant adds to a page no longer lands on top of what is there, or far below it.
- An assistant that rewrites words at the end of bold or italic text no longer makes the rest of the line bold or italic.
- An open menu closes when you press Alt+Tab or the Super key, instead of staying on top of the other windows.
- Spell check works in the Windows app and the AppImage. Their dictionaries were missing, so no language could be used.
- A checkbox no longer covers the first letter when there is no space after it. Backspace right after a checkbox removes the whole checkbox, not only its space.
- Penultimate opens faster if you show other calendars on the Start page.
- Recent pages on the Start page stay under the pointer. Towards the bottom of the stack, a page used to slide away as you reached it.
- A to-do ticked on the Start page moves under the others straight away. Before, it stayed in place until you clicked somewhere else.
- Equations are spaced the way LaTeX spaces them. Matrices no longer touch their brackets or the letters beside them, commas and `\sum`, `\int` and `\sin^2` are followed by a space, exponents sit closer to their letter, and fractions, roots and accents are less spread out.
- Brackets around a matrix or a fraction stay thin however tall they get, and enclose what they hold. A pair of bars grows the same way.
- Tags under a page title are all equally readable. From the second one on, they were fainter.
- An equation with several matrices no longer has gaps in it while you edit it. Only the matrix you are typing in makes room for its + button.

## [0.36.0] — 2026-12-20

Tested on Fedora 45 only.

### Added

- Notebook search (Ctrl+F) finds the text in PDFs placed on your pages. Those results are marked PDF, and clicking one goes to the words on the PDF page. Scanned pages without text are not found.
- Figures: + ▸ Figure in the toolbar has 2D and 3D axes, a trapezoid, a parallelogram, a pentagon and a hexagon, drawn with your pen's colour, width and line style. Tap the page to place one, or drag to set its size; Shift keeps its proportions. They can be moved, resized, filled and erased like shapes you draw.
- Files & links: a paperclip under the page title shows how many files and links the page has and opens a list of them: PDFs and images, web links, the pages it links to and the pages that link to it. Click a file or web link to go to it on the page. Buttons on each row open the original file, save a copy, open or copy a web link, or open a page beside this one. It is also in Ctrl+K.
- `\vector` in an equation inserts a column vector.
- Click into a matrix or vector and + bars appear under and beside it, as on a table, to add a row or a column. Click one of its brackets to change the brackets or delete a row or column.

### Changed

- Matrices and vectors take their size as you type: Enter goes to the next row and `&` to the next column, and each adds one when there is none. Backspace in an empty row removes it. Both keys also work from inside a fraction or an exponent in the matrix.
- `\matrix` is the one matrix in the command list. `\pmatrix`, `\bmatrix`, `\vmatrix` and `\Bmatrix` still work when typed in full.
- The up and down arrow keys move between the rows of a matrix.

### Fixed

- The pen can press the + bars and the row handle of a table. Before, it only moved the cursor, or closed the text box.
- Clicking a table's + bar quickly adds a row or column for every click. Before, every second click was lost.
- A matrix inside another matrix is no longer scrambled when its LaTeX is edited or pasted.
- The LaTeX under an open equation stays inside the window instead of running off its right edge.
- Sections you close in the sidebar stay closed. Before, one closed with its arrow opened again later, and opening a page from a tab, a search or a link left its section open for good. Now that section closes again when you go to another page that way.
- Closing a section in the sidebar no longer draws its pages over the sections below on scaled displays, and the list no longer jumps at the end when you are scrolled down.
- Text on a PDF page that was rotated or cropped can be selected where it is shown. Before, the selection was beside the words.
- The graph view moves smoothly while it unfolds and when you pan, zoom or drag a dot. Page previews no longer interrupt it while it unfolds.

## [0.35.0] — 2026-12-16

The computer app was tested on Fedora 45 only, the Android app on a Pixel 7 only.

### Added

- Android app: search. Tap the magnifying glass on Home, or hold the app's icon. It looks through titles, typed text, PDFs and, once Handwriting search is on, on your computer, your handwriting. Tapping a result opens the page at the match.
- Android app: typing. In Mark up, T and a tap starts a text box or opens the one under your finger; while reading, a double tap on text opens it. Bold, italic, colours, lists, checklists and headings are in a row over the keyboard, and Markdown works as on your computer. Formulas and tables can be typed around and deleted, not changed.
- Android app: checkboxes are ticked with a tap, while reading too.
- Android app: capture. Capture, beside New page in every section, puts a photo, PDFs or pictures on a new page, and so does sharing them from another app. Scan pulls a photographed worksheet flat, and several sheets become one PDF. The ＋ beside a page's title adds to the end of that page instead.
- Android app: a Capture widget. One tap opens Capture; made wider, it shows Scan, Photo, File and To-do.
- Android app: make pages, sections and subsections. Hold a page to rename, move, duplicate or delete it, and rename or delete a section from its ⋯ menu. What you delete goes to Recently deleted, under Settings, and can be restored.

### Changed

- A new to-do on the Start page goes to the top of the list instead of the bottom. To-dos added by an assistant over MCP and on the phone do too.

### Fixed

- Ticking a to-do no longer piles the whole list on top of itself.
- Android app: the full stops and i-dots a quick pen tap leaves show, and so do pages with a picture as their paper.
- Android app: on a tablet, what you draw after picking another page from the list goes onto that page.

## [0.34.0] — 2026-12-13

Tested on Fedora 45 only.

### Added

- The Start page works with a finger. Tap to tick or edit a to-do, add an event or change the day; drag to scroll the calendar, the to-dos or the page, and swipe sideways over the calendar for the next day. Hold an event to move it, hold it by an end to make it longer or shorter, or hold and let go for its menu. Hold a to-do to move it up or down the list. Until now a finger only worked on the pages and buttons around them.
- Your other calendars on the Start page. Add a calendar by its iCal link in Settings ▸ Saving & Sharing ▸ Calendars: Google Calendar's secret address, Nextcloud, Infomaniak, iCloud, Outlook or a WebUntis timetable. Its events show beside yours in the calendar's own colour, and all-day ones in a strip above the hours. Click one for its details. They can't be moved or changed from Penultimate. Each calendar shows in all your notebooks, or only in the ones you choose with Show in…, and can be renamed, recoloured or hidden on one computer. The list of calendars reaches your other devices with your notebooks, but each device keeps its own copy of the links. On another device, paste a calendar's link once to show it there. Calendars refresh when the Start page opens and every half hour, and follow the sync settings: with When to sync set to Only by hand they refresh only when the Start page opens or you press Refresh now, and with Wi-Fi only they wait on a metered connection. Assistants reading the agenda over MCP see these events too, marked as read-only.

### Changed

- New versions show up sooner. Penultimate now looks for an update at every launch (at most once an hour) and keeps looking while it stays open, instead of once a day, so the dot on ≡ appears soon after a release. In Settings ▸ Help & About, the switch is now called Check automatically.

### Fixed

- The update dot on ≡ no longer goes away when a check can't reach the internet while an update is still waiting.
- Switching pages after opening Year in ink no longer crashes.
- Changing a page's format keeps your notes under the title. Going from a sheet such as A4 or A4-Infinite to Infinite used to leave everything half a page to the right of the title.
- Double-clicking a page title opens it with the Select tool as well as the Text tool, and double-clicking a word in the title selects it.
- A title you're still typing is no longer lost when you switch pages or quit before pressing Enter.
- A tool icon let go before it reached a new place glides back to its own, instead of staying on top of its neighbour until you switched tools.
- Events that are already over today stay in the Start page's calendar, faded. They used to be hidden, so one you added before the current time disappeared as you pressed Enter.
- The toolbar no longer leaves a smear on the Start page when the background-activity indicator closes.
- An event title you're still typing on the Start page is kept when you click another time in the calendar.
- Ticking a to-do right after editing another one now works on the first click.

## [0.33.0] — 2026-12-10

Tested on Fedora 44 only.

### Added

- When First steps is closed or finished, it shrinks into the ≡ button and a card there shows where the Guide is: ≡ ▸ Guide… or F1. Open Guide on the card opens it. The card shows once.
- The ruler's Guide card has a Try it button, which puts the ruler on the page.
- Year in ink has two new screens. One shows the colours you wrote with, your usual line width and pen against highlighter. The other counts up the pages, sections and words you made.

### Changed

- The Guide is no longer see-through: the page behind it made the cards hard to read.
- Year in ink is now a short story, one fact per screen, instead of six busy cards. It plays itself, with a bar along the top; tap the right side to go on and the left to go back, or pause it. The story:
  - replays the first lines you wrote that year;
  - asks you to guess how far your pen went;
  - fills in the calendar day by day;
  - deals out your busiest month's page;
  - ends on your kind of writer (such as Night Scribbler) and one card with the year's numbers. Save as image saves that card.
- In December and the first days of January, Year in ink has snow on every screen. It opens by untying a ribbon, its progress bar is lit like a string of lights and the last card is a gift tag. Opened earlier in the year, it shows the year so far.
- The Year in ink notification comes from 1 December instead of 20 December, as a small snowy card in the corner with Take a look and Later. Later brings it back three days on (the third Later ends it for the season). If the app is closed while the card is up, it comes back at the next launch; until now it was gone after being shown once.

### Fixed

- In December and January the app was slow for several seconds after launch while it read the whole year to decide whether to show the Year in ink card. It now only looks for one page with ink from the year, newest pages first.
- Try it on "Erase part of a stroke" switched the eraser on but left it erasing whole strokes; it now switches the eraser to Partial. In the same way, Try it on "Select PDF text" now picks PDF Text in the select tool, "Highlight PDF text" turns Snap to text back on, and "Shape snapping" turns shape snapping on if it was off.
- The AppImage offers to put itself in your apps even when an older copy of
  Penultimate (a source install, or a stale entry) is already there: setup, the
  question at launch and Settings ▸ Help & About offer "Use this copy", and the
  old entry stays unless you say yes.

## [0.32.0] — 2026-12-09

Tested on Fedora 44 only.

### Added

- The Guide (F1, or Guide… in the ≡ menu) lists every feature by topic with its key and what it does. Not tried yet shows the features you have not used, Recently added the ones from the last few releases, and Try it picks up the tool or opens the place the feature lives. Pointing at a card plays a short animation of the gesture, such as a shape snapping clean or a calculation getting its answer. Features you have used are marked.
- After setup, a First steps card in the corner lists five things to try and ticks each one as you do it. Show me plays the gesture on a card in the middle of the page, without adding anything to the note, and picks up the tool; for a feature with a key, the keys are shown before it opens. Fold it away and a ring on the toolbar shows how far you are and brings it back. Show again, in Settings ▸ Help & About ▸ First steps, brings it back.
- Hints: from the second launch on, at most one a launch, a short card about a feature you have not used yet. Some come after you do something the long way, such as several undos in a row, undo with nothing left to undo, maths typed as plain text, text lined up in columns with tabs, the ≡ menu opened often, images added through the insert button, pages duplicated, or going back and forth between two pages. Others come once a feature is likely to help: a notebook with several pages, links or sections, long notes, a table of numbers, a lot of drawing or erasing, a pen. A hint waits for a page switch or a pause in writing, never shows while you type or a menu is open, and fades after 15 seconds if left alone. ⋯ ▸ No more hints, or the switch in Settings ▸ Help & About, turns them off.

### Changed

- Ctrl+P prints, as in other apps, and the graph plotter moves to Ctrl+Alt+P. Keys you changed yourself stay as they are.

### Removed

- The guided tour and its chapters in Settings. The Guide, First steps and hints take their place, and the last page of the setup window says so.

### Fixed

- The Start page no longer keeps the computer busy while you are not touching it. Since 0.30.0 its toolbar kept resizing itself and redrawing the whole page dozens of times a second, which made scrolling, the Recent stack and Ctrl+K lag.
- Highlighting or selecting PDF text keeps up with the pen on pages with a lot of text.
- Pointing at and scrolling the Recent stack on the Start page is smoother.
- A custom paper image now travels with the notebook. It is copied into the notebook when you pick it, so other computers and synced copies show it instead of plain paper. Paper picked before this still works on the computer it was picked on.
- Highlights on PDF pages show in pages published to the web.
- Page previews on the Start page and in your year in ink build faster, most of all for pages with photos or annotated PDFs. In the year in ink, PDF pages render without holding up the snow.

## [0.31.0] — 2026-12-08

Tested on Fedora 44 only.

### Changed

- The first launch opens a setup window before the app. In six short steps you pick light, dark or the system's look and an accent colour (one of the six, or your own from the colour picker), say whether you write with a pen or a mouse (and what the pen's side button does), choose where your notes live, and turn on updates, voice typing, handwriting search and, for the AppImage, a place in your apps. Your notes can go in a new notebook, a notebook you already have, or one brought down from kDrive or Google Drive. Nothing is written to your computer until you press Open Penultimate; close the window before that and the next launch starts setup again. What you switch on there downloads its model as soon as setup is done, with its progress in the toolbar.
- A new notebook from setup goes in Documents/Penultimate. Notebooks already in Documents/penultimate_workspace stay where they are, and setup offers to open one it finds there.

## [0.30.0] — 2026-12-07

Tested on Fedora 44 only.

### Added

- A table shows a slim + bar under it and another to its right while you type in it or point at it. Click one to add a row at the bottom or a column at the right.

### Changed

- On the Start page the toolbar shrinks to a small island in the corner with the fullscreen button and ☰. The pen and text tools come back when you open a page. Before, the whole toolbar sat over the Start page, which in fullscreen covered its top.

### Fixed

- Rotating a selection follows the pointer smoothly, even on a busy page, and letting go no longer stalls for a moment while the ink is redrawn. The selection may look a little soft while it turns and is sharp again once you let go.
- The Recent stack on the Start page scrolls smoothly and in one piece. An open sheet folds away when you scroll, and none slides out until you move the pointer; before, sheets opened and closed under the pointer as the stack moved past it. A touchpad or a smooth wheel moves it at once, without trailing behind.
- The Start page no longer lags for the first second or so after it opens. The page thumbnails were all made up front, so scrolling and pointing waited behind them.
- After you leave a table at the end of a text box with the → key, the caret sits on a new line under the table. Before, it blinked in the table's bottom-right corner.
- After you pick another folder, the welcome comes back to finish the setup. Before, a click on the window could close it and start the tour.
- A reinstall that kept your settings no longer opens straight into the guided tour without the welcome.

## [0.29.1] — 2026-12-06

Tested on Fedora 44 only.

### Changed
- In the notebook graph a sub-section is smaller than the section it sits
  in, and has no outer ring, so the two are told apart at a glance.

### Fixed
- The first launch's welcome dims the whole window. It opened before the
  window had reached its full size, so the dimming covered only part of it.
  Any prompt now follows the window when it is resized.

## [0.29.0] — 2026-12-06

Tested on Fedora 44 only.

### Added
- Penultimate can uninstall itself from Settings ▸ Help & About ▸ Danger
  zone, behind a Show button. "Uninstall, keep my notes" removes the app,
  its menu entry, settings, saved sign-ins, downloaded models and caches,
  and leaves your notebooks and their history where they are. "Remove
  everything" takes every notebook on this computer too: they go to the
  trash, or with a tick box are erased for good. A notebook whose folder
  also holds other files is left in place and named. Copies on kDrive or
  Google Drive are never touched. Before anything happens, the prompt lists
  every file and folder that goes with its size, asks you to tick what you
  understand and type a confirmation, and keeps its button shut for 10
  seconds; Remove everything's button then has to be held for 3 seconds
  while it fills. A last 10-second countdown can still cancel. Penultimate
  closes first, and nothing is removed until it has. A copy run from its
  source code keeps the code, and the prompt says how to remove the rest.

### Changed
- Settings ▸ Appearance has one Transparency slider in place of the Glass/
  Plain switch and the Clear/Frosted/Dense choice. It runs in steps of 5%
  from Solid, the flat panels Plain used to give, up to the clearest glass.
  Your earlier choice carries over: Plain is Solid, Dense 25%, Frosted 50%
  and Clear 100%.
- Your Year in Ink no longer repeats on every card that its figures were
  worked out on this computer; the introduction still says so once.
- The notebook graph shows where sections nest: a sub-section hangs off its
  parent section, the way pages hang off their section.
- The AppImage's welcome now offers to add Penultimate to your apps "with
  its icon, so search finds it", rather than to "the applications menu",
  which Ubuntu doesn't have. The later reminder and the Settings ▸ Help &
  About row say the same.

### Fixed
- Tick boxes in the welcome, in prompts and in "keep what you drew?" after
  a presentation show a tick when ticked. Before, ticked and unticked
  differed only by fill, so it was easy to untick the AppImage's offer to
  add itself to your apps while meaning to tick it.
- A ticked checklist item no longer shows a blue emoji box behind its
  orange one when you zoom in, and its words no longer move right when
  you tick it.

## [0.28.0] — 2026-12-05

Tested on Fedora 44 only.

### Added
- The Android app can sync with a folder on the phone that Syncthing or
  another sync app keeps up to date, as well as with kDrive or Google Drive.
  Pick the folder under Settings ▸ Connect a drive or folder. Settings also
  has a "Stop syncing" button now; the notebook stays on the phone.
- The Android app can switch between drives and folders without signing in
  again. "Use another" under Settings ▸ Where it syncs connects a different
  drive or folder and keeps the notebook open until then on the phone, still
  signed in. "Also on this phone" switches back to it, and it picks up where
  it left off instead of downloading everything again.
- Android app: tap the pen or highlighter again for its width and every
  colour, page history (the clock button by a page's title lists the
  versions saved on the phone, and any of them can be restored), and two
  new settings, finger drawing on or off and page history on or off. The
  colour dots now only show where they do something: not for the eraser,
  and for the lasso only while it holds ink or highlights.
- Pages remember which device last edited them. Page history shows a small
  phone, tablet, laptop or desktop icon by each version (hover it for the
  device's name on the computer; the phone writes the name out), and so do
  copies that couldn't be merged.
- While you edit an equation, its LaTeX shows on a strip just under it, with
  the caret at the same place. Click the strip or press Ctrl+L to type the
  LaTeX directly, and the equation redraws as you type; Esc or a click on
  the equation goes back. The side you are typing in is the one with the
  coloured caret. You can hide the strip under Settings ▸ Equations ▸ LaTeX
  source.
- Part of an equation can be highlighted or coloured. Select it inside the
  equation (drag, or Shift+arrows), then press Ctrl+H or pick a text colour.
  With nothing selected, it applies to the whole equation. Copying it out
  gives standard xcolor LaTeX (`\textcolor`, `\colorbox`), and pasting LaTeX
  that uses these keeps the colours. The phone shows these equations without
  the colours.
- Inside an equation, Ctrl+Left/Right jumps over a whole run of letters, of
  symbols, or a whole fraction or root at a time, and Ctrl+Shift+Left/Right
  selects that way.
- A checklist with a title line right above it shows a small progress bar
  and a count (2/5) at the end of that line.

### Changed
- Glass panels, menus and dialogs have a new edge. The page behind them no
  longer shows a second, shifted copy in a band around the edge, which on
  large panels looked like a square inside a frosted frame. Instead the page
  bends smoothly into the edge, colours behind a panel come through more,
  and light catches the rim from the upper left instead of a shine across
  the top half. The toolbar and sidebar get the same rim. The shadow now
  starts right at a panel's bottom edge; a pale gap there read as a second
  outline.
- Checklists look new. Each item has a rounded box that fills with the
  accent colour and a tick when done, and a done item fades and is struck
  through. Ticking an item no longer nudges its words sideways. The saved
  note is unchanged: it still stores ☐ and ☑.
- Nested lists show faint guide lines under each parent bullet, and quotes
  have a thin rule down their left side.
- Sync no longer asks you to pick between two copies when a page was edited
  on both devices. It merges them: what was drawn or typed on either side
  stays, a stroke or box that was changed on one device and erased on the
  other stays (the edit wins over the erase), and when the same thing was
  changed differently on both, the newer change wins. The version that lost
  is kept in the page's history as "Replaced by sync", so nothing is gone for
  good. A copy to choose from only appears now when two pages really can't be
  merged, such as the first sync of two different copies; the sidebar calls
  these "Unmerged Copies" now.
- Page history is easier to reach and to read. A clock button next to the
  ＋ under each page's title opens it, and it now fills most of the window:
  pick a version in the list to see it large beside it (the arrow keys step
  through them), with Restore underneath.
- The grey bar along the sidebar's side of the window is gone, and the page
  now reaches the window's edge. Moving the pointer to that edge shows a small
  handle, and a click anywhere along the edge opens or closes the sidebar. If
  the pointer overshoots past the window, the handle waits a moment for it to
  come back.
- Clicking a section's name in the sidebar now folds or unfolds it, like its
  arrow, instead of opening its first page. Double-click still renames it.
- Your year in ink is offered from December 20 instead of waiting for
  January: around Christmas it offers the year that is ending, and through
  January the one that just ended. It still asks only once per year, and
  until the end of January the Start page keeps a card for it, so "Not now"
  doesn't mean it's gone. In that season a little snow falls on the card and
  behind the recap (it holds still with Motion off).

### Fixed
- Highlighted typed text showed with a black background on the Android app.
- Typed text stays readable in either theme. Black text (what picking a
  colour and then Black left behind before Automatic existed) follows the
  theme like the pen's black does, colours too faint for the paper (dark red
  or purple on the dark page, yellow or orange on the light one) are drawn
  lighter or darker in the same hue, and a pasted light background under
  light text becomes a tint. Only the look changes; the notes keep their
  colours. On the computer and the Android app alike.
- Searching Settings finds more: a setting by the heading it sits under
  ("sync" finds kDrive and Google Drive) and by its buttons ("sync now"), a
  whole page by its name ("saving and sharing" and "saving & sharing" both
  find Saving & Sharing), and a few other words for things ("backup",
  "wifi", "dark mode").
- After a page was edited on two devices, sync could bring back a stroke one
  of them had erased, and show the other device a copy of its own older page
  as if it were new. Both came from setting one side aside as a copy; pages
  are merged now instead (see Changed).
- Android app: opening a page's history could crash the app when two saved
  versions of the page were identical.
- On a maximized window at 2x display scaling, pushing the pointer right
  against the screen edge didn't wake the sidebar toggle there; the screen's
  last pixel column wasn't counted as part of it.
- Going fullscreen from a maximized window no longer makes the window vanish
  and fly back in from the corner on GNOME. It goes straight to fullscreen
  and straight back.
- With strokes selected, the colour menu now offers "Automatic" too, which
  puts them back on the ink that turns white in dark mode and black in light
  mode.
- The to-do card on the Start page could come out shorter than its list, so
  the last to-dos and the "Add a to-do" field spilled over the This week card.
  It happened when the to-dos arrived after the Start page was already up, as
  they do with a sync on opening. A list that got shorter also left the card at
  its old height. The card now always fits its list and scrolls past eight rows.
- Dots made by a quick pen tap — full stops, the dots on i's, decimal
  points — show up again. A tap that recorded several samples on the same
  spot drew nothing at all; the ink was saved, just never painted, so every
  such dot already in your notes reappears. A dot is also no thinner than
  the thinnest line the same pen draws.
- Resizing an image, a PDF page or a fixed-width text box now counts as an
  edit of it. Before, only moving or typing did, so a resize left the item's
  edited time where it was.
- Page previews of busy pages (the Start page's Recent stack, Year in ink,
  the link graph) draw faster: only the ink in the part of the page they show
  is built. Year in ink keeps its previews while the app is open, and reading
  your notebooks for it no longer makes its animations stutter.

## [0.27.0] — 2026-11-28

### Added
- Releases carry the Android app: `Penultimate-android.apk` sits next to the
  Windows installer and the AppImage. It contains none of Google's
  libraries, so it also runs on phones without Google Play.
- Settings ▸ Typing ▸ Highlight table cells (off by default): moving into a
  table cell gives it a soft accent glow for a moment, so you can see where
  the caret landed.
- Assistants connected over MCP can read and keep your Start page's to-do
  list and schedule: add, tick off, reword or remove to-dos, and add, move or
  cancel events, including repeating ones and single occurrences of them.
  What they change shows on the Start page within a second.
- The Start page's calendar pages through the days ahead: the arrows by its
  heading, or a sideways swipe on a touchpad, move a day (or in the week view
  a week) at a time, up to a year ahead, with "Today" to return. Events added,
  skipped or deleted there belong to the day shown.
- The Start page's calendar has a week view beside the day view: Monday to
  Sunday side by side, switched with Day | Week in its corner and remembered.
  Click a time in any day's column to add an event there. A strip of the
  week's days sits above both: click a day to see it on its own; dots show
  which days have something on.
- The Start page shows this week's writing: how many pages you wrote in, how
  many strokes against the same point last week, a bar a day, and the
  sections you wrote in most.

### Changed
- Cloud sync keeps going while the app is in the background: at three times
  the sync interval (15 minutes at the default 5), and at once when you come
  back if the interval has passed. Time the laptop spends asleep now counts,
  so the first round after waking up isn't kept waiting.
- A page edited on two devices between syncs is now merged: strokes, text
  boxes and other items changed on each side all stay. Only when the same item
  was changed on both, such as one text box rewritten twice, is the other
  version still kept as a conflict copy to choose from in Page History.
- Sync settings now offer the same three choices as the phone app:
  Automatically (every 2 minutes to 1 hour while the notebook is open),
  When opening and closing, or Only by hand. A new Wi-Fi only switch holds
  automatic syncs while the connection is metered, such as a phone's hotspot.
  The default interval is now 5 minutes. Unless you sync only by hand, a
  change goes out on its own half a minute after it's saved, and the next
  automatic sync counts from the last one.
- The eraser takes highlights off typed text and PDF text as it does
  highlighter strokes: touch a highlight and it goes, the words stay. One
  swipe is one undo step, whatever it took.
- Highlights on typed text and PDF text can be selected like ink: click one,
  or take it in a lasso with whatever else is inside. A held highlight is
  outlined in the accent colour, line by line. Delete takes it off and
  the colour swatch recolours it. It stays with its words, so it has no
  handles to scale or turn, moving the rest of a selection leaves it where it
  is, and copying leaves it out.
- The Start page is laid out in three columns on a wide window: your recent
  pages as a stack of sheets on the left (the latest open on top, the rest
  tucked under it with their names showing; hover one and the stack opens
  around it to show its page, scroll to go through them), the calendar in
  the middle, and New page, Search, the to-do list, the week and the sync
  status with Sync now on the right.
  Narrower windows fold it into two columns, then one.
- The marks that appear around a held shape when you turn it level or upright
  are now drawn in the full accent colour and keep their thickness when you
  zoom out, so they're easy to see.
- Page History opens smoothly: its pictures of each version are drawn once
  the card has arrived, far more cheaply, and are remembered, so opening it
  again for the same page is instant.
- A first notebook is called "My Notebook" rather than after its folder,
  "penultimate_workspace".

### Fixed
- Notebook search (Ctrl+F) no longer freezes on the first search after
  launch: pages you haven't opened yet are read in the background while the
  panel is open, rather than all at once in the middle of your typing.
- The Linux AppImage no longer fails to start on systems such as a fresh
  Ubuntu with "Could not load the Qt platform plugin xcb": it now carries the
  three X11 libraries it was missing, and if the X11 backend still can't load,
  it starts on native Wayland instead of quitting.
- Printing a page that starts with an inserted PDF no longer loses the notes
  written below it: they went onto the PDF's last sheet, squeezed onto one
  piece of paper or cropped off it at actual size, and now get pieces of
  paper of their own. The same goes for notes above the PDF.
- A page saved here keeps what a newer version or the phone app wrote into it
  that this version doesn't know about, instead of quietly dropping it.
- A section whose parent section went missing (for example, deleted on another
  device) no longer takes the subsections inside it to the top level with it:
  they stay nested inside it. Whether they did used to depend on the order of
  the sections.
- The graph plotter's 3D button is wide enough for its BETA label, which used
  to run over the edge.
- A rare crash at a random moment, more likely while syncing or downloading:
  memory the app no longer needed could be cleaned up from a background task
  instead of the main one, and Qt would later reach for what was gone.

## [0.26.0] — 2026-11-21

### Added
- A small pixel pill beside the save square shows what runs in the
  background: handwriting being read (it fills as pages are read and lights
  up when done), a model downloading after you hid its card, a sync moving
  files, and a sync that failed (red, until it works again). Hover for
  details, click to go where it's explained. It stays out of sight when
  nothing is running, and re-reading the page you just edited or a quick sync
  check doesn't bring it up.
- Right-click a page or a section in the sidebar and choose "Publish to
  Web…" to publish just that page or section, without opening it first. A
  section brings its subsections along, both from there and from Publish in
  Settings. Since every publish replaces the whole site, the last question
  before publishing now says so when something is already published.

### Fixed
- A tooltip in the graph view, or on a row in a list, goes away once the
  pointer moves off what it describes, instead of hanging around until the
  pointer leaves the whole view.
- Saving with Ctrl+S no longer briefly freezes the canvas. It used to write
  every page held in memory again, changed or not — half a second after a
  search through the whole notebook — and now writes only what changed. A
  save that fails (a full disk, a missing drive) now says so, as autosave does.

### Changed
- Custom colours are picked in a colour picker of the app's own instead of
  the system's dialog. It has a field for shade and brightness, a hue strip,
  the old and new colour side by side (click the old one to go back), a hex
  field that also takes names like "teal", and your recent colours. Its
  eyedropper picks a colour from anywhere in the window, with a magnifier to
  aim it. It's used for the pen, text and fill colours and for a custom accent
  colour in Settings.
- The sidebar opens over the page instead of pushing it aside, so the page
  no longer jumps sideways when you open or close it.
- Handwriting search reads far more of your notes. Lines written close
  together used to be skipped entirely; they are read now, and so are
  formulas next to an integral sign or a large bracket. A letter with a long
  tail no longer shrinks the rest of its line until it can't be read, and
  shading is no longer read as words. On a test notebook the share of
  handwriting that gets read went from about half to nearly nine tenths.
- Handwriting search ignores accents and umlauts ("für" finds a "fur" the
  recogniser read), and finds a phrase that runs on to the next line.
- Recognised handwriting no longer contains stray Chinese or Japanese
  characters, which formulas and arrows used to come back as.
- Notebooks with handwriting search on are read again once in the
  background, so existing pages pick all this up.

## [0.25.0] — 2026-11-20

Tested on Fedora 44 only.

### Added
- To-dos can be put in a different order. Hover one and drag it by the dots
  on its left; the others slide out of the way. On a phone the dots are
  always there. The order syncs, and a reorder on one device holds even if
  the other device edited the list at the same time.
- Events on the Today card have details. Right-click an event (hold it, on a
  phone) to add a place, which opens in Google Maps, and notes of your own.
  The details also set how an event repeats: daily, weekly, monthly or
  yearly, or every few days, weeks, months or years. The right-click menu
  can skip a repeating event for one day or delete the whole series.
  Hovering an event shows its place and notes.
- Tables continue a run of numbers. After three numbers along a row or
  column, such as 0, 10, 20, the empty cells after them show the rest in
  grey, and Tab or a tap fills them in as one undo step. Steady steps and
  steady ratios both count, and so do numbers with text around them
  ("Week 1", "10 %", "2,5 cm").
- Plot Table, in a table's menu, opens its numbers in the graph plotter as
  points: the first column of numbers is x, each further one a series, and
  a header row names them. Line of best fit adds the least-squares line as
  an expression and shows R².
- The guided tour shows the real thing. Steps about settings open Settings
  at the right page and light the group they describe; search and the frame
  panel open for their steps, and the plotter for its own. A step that asks
  you to click something rings it with a pulse and lets the click through,
  and clicking moves the tour on. A chapter that ends in Settings leaves you
  there. Long settings groups keep their top part lit so the card can sit
  beside it.
- The tour has a Tables step, the Pen chapter has separate Pen buttons and
  Ink steps, and a new tip about table suggestions appears once a notebook
  has a table.

### Changed
- The highlighter no longer has separate Freehand and Text modes. A stroke
  that starts on the words of a text box or a PDF marks them, and a tap marks
  one word. A stroke started anywhere else draws, and so does one that leaves
  the text it started on, such as a circle around a word. "Snap to text" in
  the highlighter's menu turns the marking off.
- The graph plotter is rebuilt. Expressions are typed in the same equation
  editor as text boxes, so `^` raises, `/` makes a fraction and `sin`, `ln`,
  `sqrt` or `pi` turn into their symbols as you spell them; LaTeX can be
  pasted in. Any other letter in an expression gets a slider, with a play
  button that sweeps it. The plot follows the pointer with a read-out that
  snaps to roots, turning points and intersections, and a click pins a
  point's label. The selected curve's key points are listed beside it,
  nearest first. Zoom, fit and home float on the plot, and the window,
  grid and markers moved into a settings panel. The view glides instead of
  jumping, and sliders animate the plot as they move.
- Inserting a plot shows a preview first, with a size, a fixed or current
  range, and a choice of legend, pinned labels, grid and a transparent
  background. Plots can also be copied or saved as PNG or SVG.
- Curve colours come from your accent colour and follow the theme.
- 3D surfaces draw without matplotlib and are marked beta in the plot type
  switch, still behind the experimental setting.
- The sidebar slides in and out instead of popping, and the strip at the
  window's edge lights up gradually when you point at it.
- Switching the sidebar between Notebook and Pages slides the list across in
  the direction you switched.
- The graph view and the graph plotter grow into place when they open, and
  shrink away when you go back to your notes.
- Opening a page from the Start page grows its card into the page.
- Picking a category in Settings fades the new page in, rising slightly,
  instead of swapping it at once.
- The AI Studio is redesigned so each thing has one place. What will be
  sent is a row of chips inside the box you type in, and the open page's
  chip has a menu to keep it when you change page. The model is a button in
  the same box, and its list leads on to AI settings. An empty conversation
  starts with six tiles (summarize, explain, flashcards, quiz, key terms,
  check my notes) whose options show when you point at them, plus your last
  few conversations; once you've asked something, the same actions are
  behind the ✦ button. The header menu is gone. Filling the window, a left
  column lists cards due and your conversations by day, and the material
  column is gone. The latest answer always shows Put on the page, Make
  cards, copy and ask again; older answers show them when you point at
  them. The Cards tab shows how many cards are due on the tab itself and in
  a summary at the top with Review now. Review shows question and answer
  with their labels, and each grade shows when the card comes back and its
  key; Esc ends a review. Connecting a model starts from a short list: a
  recommended choice, the providers you may already use, the ones that run
  on your computer, and the rest behind More.
- Dragging an event to the top or bottom of the schedule scrolls the day
  smoothly, so it can be moved to a time that isn't shown. Dragging the
  hours themselves now scrolls smoothly too, not an hour at a time.
- Clearing a repeating event's name takes away only today's occurrence, not
  the whole series.

### Fixed
- Switching pages in Settings no longer jumps sideways at the end of the
  fade, and the switch is quicker and steadier.
- A to-do or event edited on another device could be lost if the change
  synced in shortly before you changed the list here. The two are now merged.
- The `\command` suggestions in an equation open under the caret. They used
  to open under the start of the equation, far from where you were typing in
  a long one.
- An equation in a text box keeps the size you give it. It used to go back
  to the box's size the next time the page opened; its colour went back
  the same way.
- Saving an event's details no longer fails. A place, notes or a new repeat
  typed into the details card were lost when you pressed Save.
- Opening or leaving the graph plotter no longer flashes white on a dark
  theme.
- A curve that ends where the function stops being defined now reaches its
  end. `sin(x)^(x−3)` used to stop short of (π, 0), and the same went for
  any curve that falls steeply into such an edge.
- The plotter's read-out is easier to bring up and stays with the pointer.
  A steep curve is as easy to catch as a flat one, and once caught, a curve
  keeps following the pointer when it drifts a little off the line.
- The pen's cursor no longer gets stuck showing over the toolbar and sidebar.
  After certain errors it stopped being taken down when the pen left the
  page, for the rest of the session. It now also goes away when the page is
  hidden behind another view.

### Removed
- The PDF menu's "Show Page Text…" window. Select text on the page with the
  select tool's PDF Text mode, or use "Copy Page Text".

## [0.24.0] — 2026-11-17

Tested on Fedora 44 only.

### Added
- A partial eraser: pick Partial from the eraser's menu and it erases only
  the part of a line under it, not the whole stroke. What's left either side
  stays as it was, and so does the paper. Rectangles and other snapped shapes
  can be cut too. A swipe is one undo step.
- Closed shapes can be filled. Select a rectangle, ellipse, triangle or a
  loop you drew by hand and press Fill next to the colour swatch. The inside
  gets a see-through tint of the shape's colour, so anything written inside
  stays readable. The arrow beside Fill picks a colour of its own for the
  inside, so a shape can have a green outline and an orange fill.
- PDF text can be highlighted. Select it in the select tool's PDF Text mode
  and press Ctrl+H or right-click ▸ Highlight Selected Text, or drag over it
  with the highlighter in Text mode (a click marks a word). The mark takes
  the highlighter's colour and moves with the PDF. Marking the same text
  again takes it off, and so does right-click ▸ Remove Highlight.
- Ask about a selection: with the AI Studio on, the selection's pill has an
  Ask button. A small card opens beside what you selected: pick Explain,
  Summarize or Key terms, or type your own question. The answer stays next
  to your notes, with Simpler, Make cards and Put on the page under it, and
  carries on in the Studio from the button at the top. Nothing is sent until
  you ask.
- Sync with Google Drive. Settings ▸ Saving & Sharing ▸ Sync ▸ Google Drive
  connects a notebook to a Penultimate folder on your Drive, the same way
  kDrive does: you sign in to Google in your browser, and the app can reach
  only the files it puts there itself. Open a notebook… brings one down on
  another computer. It needs an OAuth client of your own from the Google
  Cloud Console (a client ID and secret, asked for once). Desktop only for
  now.

### Changed
- Settings now cover the whole window instead of floating in a card over the
  page. The categories sit in a wider rail with a search box (press / to
  search), each page has room for its descriptions, and Appearance shows a
  live preview of the theme, accent and glass. The button at the top, or Esc,
  takes you back to the page you were on.
- The AI Studio's pane is roomier: larger text, plain question bubbles,
  proper buttons under each answer, and what will be sent shown just above
  the box you type in. The edge you drag to resize it now has a handle, like
  the one between two pages in split view.
- The Studio's full-window view has its own layout: decks and earlier
  conversations on the left, the conversation in the middle, and the material
  that goes with your question on the right.
- Reviewing flashcards gets the window to itself. The card sits in the middle
  and turns over to show the answer, with the grades just under it. Done puts
  the Studio back where it was.
- The select tool always draws a lasso. The Rect and Ellipse styles are gone,
  and PDF Text mode lassoes when you drag away from the text.
- PDF pages turn dark on a dark theme, so writing over them stays readable;
  colours keep their hue, and photographs on the page are left exactly as
  they are. Settings ▸ Appearance ▸ Dark PDFs turns it off.
- The floating page map can be carried to another corner by the handle on
  its top edge.
- The chips under a page's title and the + under a sheet can be tapped
  with the pen or a finger, under any tool. The pen used to write over
  them and a finger only moved the page. They act when you lift, so a
  press you drag away from does nothing, and the + keeps a tappable size
  when the page is zoomed far out.
- A web address in a prompt, such as where to make a kDrive token or a
  Google client, is a link you can click, and the prompt's text can be
  selected and copied.
- The preview on Settings ▸ Appearance now shows what that page can't
  show on itself: a panel floating over a page in the Glass or Plain
  style and density you pick, the sidebar on its side, and the page map
  where it will sit. Changing Motion replays the panel arriving at that
  speed. Before, it only repeated the theme and accent the whole window
  already wears.
- A selected line, arrow or curve shows a box around it, like any other
  selection. It is still reshaped by the two round handles on its ends.
- Autosave, version history and how long deleted pages are kept are set
  right on Settings ▸ Saving & Sharing. They used to be behind an Open…
  button that closed Settings and put a card over the page.
- Keyboard shortcuts opened from Settings open on top of Settings, and
  closing them leaves you where you were.
- The Start page's Today card has been reworked. It now runs across the
  page under New page and Search, with the to-dos on the left and the
  schedule on the right, and the recent pages come after it. In a narrow
  window the schedule goes under the to-dos as before.
  - A long to-do wraps onto as many lines as it needs instead of being cut
    off at the card's edge. Click it to edit it in place; Enter keeps the
    change, Esc drops it. To-dos you haven't done come first, and the
    heading counts what's left.
  - Drag an event in the schedule to move it, or drag its top or bottom
    edge to make it longer or shorter, in 15-minute steps.
  - Clicking an event renames it in a proper field over the event. Typing
    a time in front of the title ("9-10:30 Gym") still sets its times.
  - The card grows with the list, the "earlier" and "later" notes no
    longer sit on an hour line or an event, clicking one jumps to those
    events, and Back to now returns to the present hour.
- When the app crashes outright, what it was doing at that moment is saved
  and shows up in crash.log at the next launch, and warnings that used to
  go only to a terminal are kept in warnings.log. Both sit in the app's
  data folder.

### Fixed
- Ink no longer disappears from the page while you work. Strokes could drop
  off the screen at random moments, often several at once, and came back
  after a restart. They were never lost from the file. The cause was in the
  Qt binding, which could hand a stroke over to be cleaned up while it was
  still on the page.
- In split view, pinching on the touchpad zooms in where your fingers are
  again, not at a spot off to the side.
- Writing no longer disappears under a pasted picture. A picture or PDF
  pasted onto existing ink covered it until the app was restarted; pictures
  now always sit under the writing, as they already did after a restart.
- Deleting a picture now deletes the writing on it too, and undo brings both
  back. Before, the writing vanished from the screen but stayed in the page,
  so undo brought the picture back bare and a restart put the writing back
  without the picture under it.
- Resizing a selection by a corner handle no longer jumps in size. Moving
  the pointer sideways while pulling outwards could flip it from growing to
  shrinking over a pixel or two; the corner now slides smoothly along its
  diagonal towards the pointer.
- Panning with one finger no longer zooms at the same time. A finger whose
  lift the system lost could stay on record as still touching, so a later
  one-finger pan worked like a pinch against it until a menu was opened. A
  touch that hasn't moved for a few seconds while another one moves is now
  ignored.
- Dragging a page or section in the sidebar carried a solid black box.
  The dragged row is now see-through, so the marker and the rows under it
  stay visible.
- The Saving & Sharing page in Settings was headed "Saving && Sharing".
- The eraser's button had a menu (Whole strokes / Partial) but no arrow to
  show it.
- The right-click menu on a PDF looked like a plain system menu. It matches
  the app's other menus now, with the text actions first.
- kDrive sync no longer reports a copy "from another device" when this device
  was the only one editing. It happened when a page was saved again while
  its upload was still on the way: the next sync took the upload for someone
  else's edit, and could do so again right after you discarded the copy.
- On a HiDPI screen the pen, highlighter, eraser and laser cursors sat a few
  pixels down and to the right of where the ink landed. They are centred on
  the pointer again.
- PDF forms you filled in another program now show what you entered. Text
  fields, checkboxes and radio buttons used to come out blank.
- The highlighter no longer slows down when you go back and forth over the
  same spot. Each new bit of a stroke used to redraw everything already
  drawn, so long strokes kept getting slower.
- An empty selection box could stay on the page, in blue, where it could
  not be moved, deleted or dismissed until the page was reopened. It was
  left behind after rotating a selection and then switching tools.
- Rotating a selection no longer spins it when the pointer passes close to
  the middle of the selection. The turn slows down there instead.
- After changing a page's format, parts of the old format could stay on
  screen around the page until you zoomed.

## [0.23.0] — 2026-10-30

Tested on Fedora 44 only.

### Added
- A page map shows where you are on the page: a small picture of the page
  with the part you're looking at marked on it. It sits at the bottom of the
  sidebar, and with the sidebar folded it rises into a corner of the canvas
  while you scroll or zoom, then fades away. Click or drag on it to move
  around. Settings ▸ Layout ▸ Page map can keep it in the sidebar only, pin
  it in the corner, or turn it off.
  It moves on springs: the floating map grows out of its corner and settles,
  lifts a little under the pointer, takes the shape of the page, and fades
  from one page's picture to the next when you switch.
- Dragging a page or section in the sidebar and resting on a folded section
  opens it after a moment (the section fills up as it gets ready to open).
  Sections opened this way fold again if you drop somewhere else, and the row
  you dropped glows briefly where it landed. Sections now slide open and
  closed instead of jumping.
- Dragging a page or section near the top or bottom of the sidebar's list
  scrolls it, faster the closer you go to the edge, so you can reach rows
  that are out of view.
- Settings ▸ Appearance ▸ Motion sets how fast panels, menus, the sidebar
  and the page map move: Quick, Normal, Relaxed, or Off to have them appear
  straight away.
- Settings ▸ Canvas ▸ Grid lines makes the grid, dots and lines on the paper
  fainter or stronger, on screen and in print.
- Settings ▸ Writing ▸ Font picks the font new text boxes are written in,
  from the fonts on your computer. Boxes you already wrote keep theirs.
- While presenting, the Back and Forward keys (on presentation remotes and
  some keyboards) go to the previous and next slide.
- Hold Shift or Ctrl with the select tool to add to the selection: click an
  item to add it (or click a selected one to take it out), or draw around
  more items to add them.
- Insert Image and Insert PDF no longer drop the file in the middle of the
  view. A preview follows the pointer and you click or tap where it should
  go (Esc cancels). Bring it near the page's middle and it snaps to the
  middle, under the title; bring its top near the title and it snaps to just
  below it. A line shows when it has snapped.
- The guided tour covers more of the app: new parts on organising notes
  (notebooks, templates, links, search, split view), presenting, and saving
  and sharing, plus steps on the command palette, calculations, spell check,
  selecting and the graph plotter. The wording is plainer throughout.

### Changed
- New pages are A4 Infinite (A4 wide, growing downwards) instead of an
  unlimited canvas. Pages made from a template keep the template's paper.
- The guided tour opens your last page instead of running over the Start
  page.
- The highlighter goes much wider than the pen (up to 48 instead of 15), so
  one stroke can cover a line of writing.
- With the Presentation card open, the canvas stays still, like it does under
  the other cards: scrolling and zooming behind it lagged and left copies of
  the card on screen. Clicking the canvas still draws frames; close the card
  to move around.

### Fixed
- Dragging in the sidebar moves what you grabbed to where the marker shows.
  Dragging a section used to carry off its first page instead, and a page
  let go between two sections or below the list ended up in the notebook's
  first section. A page dropped on a section's row now goes into that
  section, and a page between two pages lands between them. Moving a section
  keeps the page you have open.
- A page listed by two sections opens in the one whose folder holds it,
  instead of jumping to whichever section comes first alphabetically when
  the app starts.
- Right-clicking a section in the sidebar no longer unfolds the section of
  the page you have open and shows the menu for whatever row moved under the
  pointer.
- The highlighter's cursor is a round, see-through dot in the colour of the
  mark it leaves, instead of a solid square.
- Typing `3. ` (or any other number) at the start of a line starts a
  numbered list at that number instead of at 1.
- The frosted background of the command palette (Ctrl+K) and the tag and
  link picker no longer squashes the page behind it when the list gets
  shorter as you type.
- Pasting now selects what you pasted instead of leaving the original
  selected. Tapping Paste lets go of the old selection straight away.
- An image or PDF placed over the page title now goes just below the title,
  on every page format, instead of covering it.
- When you insert every page of a PDF, the whole stack is selected, so you
  can move all the pages at once.
- Pressing Enter with the slide overview (M) open now enters the slide you've
  picked, instead of moving to the next one.
- An integral, sum or product with no limits no longer shows two empty
  dotted boxes beside it once you're done editing it, including in equations
  you wrote before. The boxes come back while you edit it, so you can still
  add limits.
- Dots, hats, bars and arrows over a single letter in an equation (`\dot{x}`,
  `\hat{A}`) now sit just above the letter and lean with it when it's in
  italics, instead of floating high and to the left. A bar over a letter
  with a flat top, such as z, no longer reads as an equals sign.
- Notes written on a GNOME desktop now look the same on the phone and on
  Windows. Without the desktop's font, numbers came out twice as wide, spaces
  were huge, the limits of integrals sat a line too low and boxes grew past
  the ink drawn around them. The app now brings that font (Adwaita Sans) with
  it, and a note in any other missing font falls back to an ordinary text font.
- On the phone, tabs and indented lines in text boxes are no longer a third
  wider than on the desktop.
- Page thumbnails on the Start page, in the link graph and in the year recap
  appear several times faster for pages with a PDF in them, and are sharper.
  Each one used to render every PDF page at print resolution.

## [0.22.0] — 2026-10-11

Tested on Fedora 44 only.

### Added
- **Start page.** The app now opens on a Start page, and you're back on it
  when you close your last tab or press Ctrl+D. It shows the page you last
  edited, a New page button that says which section the page goes in, search,
  and your most recently edited pages with previews. Click the notebook's name
  there to switch notebooks. Settings, search and the other panels open over
  it, which they couldn't over the old empty screen. A tab session from the
  last 6 hours still comes back as you left it. To open on the page you were
  last on instead, turn off Settings ▸ Features ▸ Show Start on launch.
- **The Start page on the phone.** The phone reopens the page you were
  on, and after more than six hours away opens on the Start page instead
  (Settings ▸ After a few hours away). Back closes what's open, then goes to
  the Start page; Back twice there leaves the app.
- **Today on the Start page.** A to-do list that carries over from day to day
  (ticked items stay struck through until the next morning) and today's
  schedule, which follows the clock and marks the time now; scroll or drag
  it to see the rest of the day. Click an empty
  time to add an event, or type a time with it ("9-10:30 Gym", "Call at
  3pm"); click an event to change it, and clear its text to remove it. Both
  are saved in the notebook, so they sync with it, and edits made on two
  devices are combined.
- **Sums and products in calculations.** `\sum_{i=1}^{10} i^2 =` in an
  equation answers 385, and `\prod` works the same way, nested ones
  included.
- **Sync with Infomaniak kDrive.** Settings ▸ Saving & Sharing ▸ Sync connects
  a notebook to a Penultimate folder on your kDrive with an API token. No other
  app needed, and it works on plans without WebDAV. Changes go both ways while
  the notebook is open. Another computer gets it with Open a notebook from
  kDrive. A page changed on two devices keeps both versions in its History
  panel, and section renames and reorders made on different devices are
  combined. The token stays in your system keyring until you choose Forget
  token. **Sync every** sets how often it syncs while a notebook is open, from
  30 seconds to 30 minutes; opening and closing it always sync.
- **Sync keeps what it replaces.** When a sync is about to overwrite or remove
  a page on this device with another device's version, it saves the notebook
  to History first. The page's History panel lists it as "Before sync", so a
  rename or edit made elsewhere can always be undone. This follows the
  History setting, and does nothing when History is off.

### Changed
- **Xournal++ import keeps each file as one note.** A file's pages are
  stacked down a single note titled with the file's name, instead of one note
  per page. Notes are sorted oldest first, by the date in the file's name
  when it has one (12.01.2026, 19.01.26 or 2026-01-12), otherwise by when the
  file was created. A note Xournal++ only kept as an autosave comes in under
  its own name. Folders become sections, and folders inside them become
  subsections. A folder that only holds other folders, like a year with one
  folder per course, is skipped, so its folders become the sections. PDFs in
  the folder that no Xournal++ note was written over can be imported as notes
  too; you're asked first.
- **Alignment guides prefer what's nearby.** A dragged selection lines up with
  the neighbour beside it rather than something that happens to match from the
  far side of the page, and the guides are a touch easier to see.
- **Answers are only as precise as the numbers you typed.** They follow the
  significant-figure rule from school: `3,5 × 2,14 =` gives 7,5,
  `2,0 × 3 =` gives 6,0, and a 5 rounds up. A sum keeps the fewest decimals,
  so `12,5 + 0,123 =` gives 12,6. Calculations with only whole numbers stay
  exact (`2^40`), and `1/3` shows six figures instead of twelve.
- **One Windows download.** Releases offer just the installer,
  `Penultimate-Setup.exe`; the zip is gone. A copy unpacked from an older zip
  still runs, and its update check sends you to the download page.

### Fixed
- **Restoring a page version asks "Restore", not "Delete".** The confirmation
  had a red Delete button although nothing is deleted (the current page is
  saved to History first). The card also now leaves as soon as you confirm,
  instead of after the page has reloaded.
- **Text boxes look the same on the phone as on the computer.** Android
  measures fonts differently, so on the phone typed text came out a quarter
  smaller while equations kept their size, and lines broke in other places.
- **Opening a page no longer marks it as edited.** A page picked in the
  sidebar showed as edited the moment it opened, and text boxes counted as
  changed every few seconds whether or not anyone typed in them.
- **Pages keep their order when a sync brings them in.** A section saved
  while some of its pages were still arriving from another device put those
  pages back at the bottom in a jumbled order. A notebook opened from kDrive
  also no longer opens before it has finished downloading, and a download
  that stopped part way carries on in the same folder.
- **Opening the notebook you already have from kDrive syncs it instead of
  downloading it again.** A copy that had lost its link to kDrive said "Not
  syncing", and choosing it from kDrive started a whole new download beside
  it. On the phone, a download now also shows how many files have come,
  even after the sync sheet was closed and opened again.
- **Equations no longer change size under your handwriting.** Picking a
  size in the Text size menu, or opening the page on a device with a
  different font, used to resize every equation in every text box the next
  time the page was saved and opened. Underlines and highlighting drawn around
  them then pointed at nothing. A text box now keeps the font it was saved
  with, and the Text size menu only sets the size for new boxes.
- **Text boxes with equations stay where you put them.** Opening a page could
  throw every box that held an equation into the top-left corner of the page,
  stretched to full width, and lose any rotation they had.
- **A pen touch that starts without pressure writes.** Some pens report no
  pressure for the first instant of a touch, which the app took for the side
  button: the stroke became a selection drag and moved the ink under it, and
  select stayed on for the strokes after.

### Removed
- **Daily pages.** The Start page's to-do list and schedule replace them,
  along with their setting and template. Daily pages you already have now show
  as a normal "Daily" section in the sidebar.

## [0.21.0] — 2026-10-05

Tested on Fedora 44 only.

### Added
- **Calculations answer themselves.** End a calculation with `=` in a text
  box or an equation and the answer appears greyed out after it; Tab or a
  tap keeps it. Plain text (`3 × 420 =`, `3,5 · 2 =`, `√2 =`, `sin 30° =`)
  and equations (fractions, roots, powers) both work, and text before the
  sum on the same line is left alone.
- **Assistants can draw TikZ diagrams.** Two new MCP tools, `add_tikz` and
  `edit_tikz`, compile TikZ with the TeX installation on your computer and
  put the result on the page below what is already there. `read_page`
  returns each diagram's source, so an assistant can revise a diagram rather
  than add another. Needs `pdflatex` and `pdftocairo` (poppler-utils). The
  compiler runs in a bubblewrap sandbox when one is installed, with no access
  to your home folder or the network. Pictures that try to read or write
  files are refused either way.

### Changed
- **SVG pictures stay sharp when you zoom in.** They used to be drawn once
  at a fixed size and blurred when enlarged.
- **Diagrams follow the theme:** black lines and labels turn light on a dark
  page.
- **A diagram an assistant adds while you are typing on the same page
  appears straight away,** instead of being set aside as a conflict copy.
  The same goes for one it redraws.
- **Page dates show the date instead of a weekday.** Hovering a page title
  used to say "Monday, 10:00" for anything from the past week, which made
  pages hard to order at a glance. It now reads "28 Sep, 10:00". The
  page history panel uses the same format. Today and Yesterday are unchanged.
- **Split view draws a line between the two pages,** so two blank sheets side
  by side no longer blend into one.

## [0.20.0] — 2026-10-04

Tested on Fedora 44 only.

### Changed
- **The command palette (Ctrl+K) only offers what would do something right
  now.** Bullet list, numbered list and checklist appear while you're typing in
  a text box, and the palette no longer closes that box, so they land in it. It
  leaves out the tool you already hold, Redo with nothing to redo, the
  presentation commands on a page without frames, next/previous tab with one
  tab open, and the duplicate Redo. Toggles say which way they go: *Enter
  fullscreen* or *Leave fullscreen*, *Show* or *Hide the notebook sidebar*.
- **Lighter on the processor, and so on the battery, with nothing taken
  away.** Dragging a selection is about four times cheaper per frame on an
  ordinary page and about six times on a dense one. Letting go of it costs
  half what it did. Resizing handwriting is about five times cheaper per
  frame, and the ink still keeps its width. On infinite pages, hovering, scrolling, erasing and the
  blinking text cursor no longer check every stroke on the page each time.
  A big page needs about half the background work after it opens. The logo
  shown when no page is open stops redrawing between its animations.

## [0.19.0] — 2026-10-03

Tested on Fedora 44 only.

### Added
- **A Windows installer.** `Penultimate-Setup.exe` puts Penultimate in the Start
  menu (and on the desktop if you like) and in *Installed apps* to uninstall.
  It needs no administrator rights. The zip stays, for running it without
  installing.
- **The installed Windows version updates itself**, as the AppImage already
  did: *Update and restart* downloads the next installer, which waits for the
  app to close, replaces it, and opens it again.
- **A welcome on first launch.** It shows where your notes are kept, lets you
  move them to another folder before you start, and asks whether to check for
  updates. The AppImage also asks here whether to add itself to the
  applications menu. Before, the first launch opened a bare folder picker
  before the window had even appeared.
- **Uninstalling cleans up after itself.** The Windows uninstaller and the new
  `./install.sh --uninstall` always remove your saved API keys, and offer to
  remove your settings and the downloaded speech and handwriting models too.
  Your notes are never touched.
- **Free up a model's space.** Once dictation or handwriting search is turned
  off, *Settings ▸ Features* offers to delete the model it downloaded.
- **The AppImage can take its menu entry back off**, under *Settings ▸ Help &
  About*, so deleting the file doesn't leave an entry that opens nothing.

- **Resize table columns by dragging the lines between them.** The pointer
  turns into a ↔ over a line while you are typing in the box. Columns keep
  their proportions when the box is resized, and an inserted column takes
  its room from all the others rather than squeezing the last one.
- **More table commands.** A table's menu can now insert a row above as well as
  below, a column left as well as right, and delete the whole table.
- **Limits in equations.** `\lim` sets "lim" with two boxes underneath, *x* → *a*,
  which Tab moves between; `\liminf` and `\limsup` work the same. Pasted
  `\lim_{x \to \infty}` comes in as one. Also in *Insert equation*.
- **Marks over and under in equations.** `\overset{!}{=}` and `\underset`
  set a small row over or under anything; `\overbrace` and `\underbrace` draw
  a curly brace with a label at its tip; `\xrightarrow` and `\xleftarrow`
  stretch under their label. Up and Down move between the rows.
- **Boxes, strike-outs and letter styles in equations:** `\boxed`, `\cancel`
  (also `\bcancel`, `\xcancel`), `\pmod` for (mod *n*), and `\mathcal`,
  `\mathfrak`, `\mathbb`, `\mathbf` letters — 𝒜, 𝔄, 𝔼, **v**. *Insert equation*
  has them under *Over & under*, *Box & strike* and *Letters*.
- **More equation commands:** `\bigoplus` `\bigotimes` `\coprod` `\bigwedge`
  `\bigvee` and other large operators, `\ddot`, `\binom`, `\Bmatrix`, `\bmod`,
  and about forty symbols, among them `\nexists` `\models` `\vdash` `\lesssim`
  `\subsetneq` `\hookrightarrow` `\rightleftharpoons` `\square` `\checkmark`.

### Changed
- **Tables get a proper menu handle.** While the caret is in a table, a small
  grip beside its row opens the table menu. It replaces the grey arrow that
  over the line above the table and that clicks often missed. The menu
  entries read in full ("Insert Row Below" rather than "+ Row").
- **Table lines are a warm grey** that reads on both light and dark pages,
  instead of a dark slate that almost vanished in dark mode.
- **One menu entry, however you install.** `install.sh`, the AppImage and its
  "Add to menu" offer now write the same Linux menu entry and icons, from one
  place in the app.

### Fixed
- **A table in a new text box is no longer squeezed to a letter a line.** It
  took the width of whatever text the box held so far; it now gets the full
  width a growing box would.
- **Changing a table is one undo step.** Adding or deleting a row or column
  used to merge into the typing around it, so undo took both back at once.
- **Clicking into a table near the top of the page no longer nudges its box
  down.**
- **Ctrl+T inside a table no longer puts a second table in the cell.**
- **Shift+Tab works in text boxes.** It never reached the box, so it neither
  moved back a table cell nor outdented a list item.
- **Tab and Shift+Tab land after a cell's text**, not in front of it, so typing
  on adds to the cell instead of pushing its words along.
- **An equation in a table cell draws in the cell.** It was drawn at the top
  left of the box, over whatever text was there, with a blank gap where it
  belonged.
- **Undoing the deletion of an equation brings back what it said.** It came
  back as an empty box, because writing inside an equation was never recorded
  as an undo step. Changes inside an equation are now a step of their own.
- **Backspace in an empty subscript or superscript removes it.** It used to
  jump in front of the letter and leave the empty box behind. The same goes for
  any box a formula can do without: an empty exponent, a limit under a sum, an
  nth-root index, a label on a brace. Backspace under an empty fraction bar
  takes the fraction back out.
- **Deleting inside an equation goes a character at a time.** Backspace just
  after `x²` or a fraction deleted the whole thing; it now steps in and
  deletes the last character. The Delete key, which did nothing in an equation,
  now deletes forward.
- **The arrow keys step into exponents, fractions and roots** instead of
  jumping over them, so the keyboard reaches every part of a formula.
- **`/` takes the whole term before it.** `12/` put only the 2 over the bar,
  `a+/` put the + there, and `(a+b)/` took just the bracket. It now takes `12`,
  nothing, and `(a+b)`.
- **Equation spacing.** A leading sign hugs what it signs (`−x`, `e^{−x}`,
  `+∞`), and relations such as ∈, ⊂ and ≅ get the same room as = does.

## [0.18.0] — 2026-10-02

Tested on Fedora 44 only.

### Changed
- **Undo in text goes a phrase at a time.** Typing is taken back in short runs
  instead of a whole line or a whole visit to the box at once. A new run starts
  when you pause, press Enter, finish a sentence, switch between typing and
  deleting, move the caret, or format something. The ↶ menu names each run,
  e.g. *Type "hello world"*.
- **One history for text and the page.** Ctrl+Z inside a text box now carries
  on into the strokes and moves made before it, rather than stopping when the
  box's own edits run out. Ctrl+Y and Ctrl+Shift+Z redo inside a box as well.
  Emptying a box and clicking away is one step, and undoing it brings the box
  back with its text.

### Fixed
- **Ctrl+Z and Ctrl+Y did nothing on the page** (since 0.15) — only the toolbar
  buttons worked. Spoken "undo" was affected the same way. In split view the
  keys now act on the side you're working in.
- **A custom text size now resizes the selected words.** Choosing "Custom
  size…" while typing used to close the box and drop the selection, so the new
  size only applied to the next box.

## [0.17.0] — 2026-10-01

Tested on Fedora 44 only.

### Added
- **A copy button on the selection**, in a small pill that floats above it,
  next to delete (with a gap and a divider between them). It shows a tick when
  it has copied, and moves below the selection when there is no room on screen
  above.
- **Paste without a keyboard.** While there is something to paste (a canvas
  copy, a screenshot or copied files) a Paste pill shows in the toolbar. Tap
  it and a see-through copy follows the pen or mouse; tap the page to put it
  down there. A finger tap works too. Each tap on the pill pastes once, as
  often as you like; Esc or a right-click calls it off.
- **Alignment guides when moving things.** A dragged selection catches on the
  edges and centres of nearby text boxes, images and shapes, and on the
  paper's edges and middle, with a guide line showing what it lined up with.
  Next to two items in a row it also catches at the same gap they keep, or
  centred between them, and marks the equal gaps. Handwriting doesn't pull.
  Switch it off in Settings › Canvas › Arranging.
- **AI Studio, for studying your own notes.** Turn it on in Settings › AI and
  it opens beside the canvas (Ctrl+J). It can summarize a page (brief, detailed,
  outline or Cornell style), explain something at the level you pick, write
  flashcards, quiz you, list the key terms (and tag the page with them), or
  check your notes against the source. Annotated PDF pages and handwriting are
  sent as screenshots, so the model sees your highlights and margin notes as
  they are. Typed text, equations and the PDF's own text go as text. You can
  also add a selection, snip any area of the canvas, send a whole PDF or
  section, or attach a file. Answers show equations properly and cite your
  notes: each point gets a number, the words it rests on are listed under the
  answer, and clicking one opens the page with that passage flashed. Answers
  can be put on the page as a text box with real, editable equations.
  Right-click a PDF page to explain, summarize or make flashcards from just
  that page. For a longer session the Studio can fill the window (⤢ or
  Ctrl+Shift+J, Esc to put it back beside the page).
  Starting a new conversation keeps the old one for 30 days (star it to keep
  it for good); ⋯ › Earlier conversations lists them, and the ones open on
  other pages, to pick up where you left off.
- **Page previews in the graph.** Hovering a page in the notebook graph shows
  the top of it.
- **Flashcard decks with spaced repetition.** Generated cards are listed for
  you to edit or untick before you keep any of them. Decks live in the
  notebook, so they sync with it. Review them on the Studio's Cards tab (Space
  to flip, 1–4 to grade, Ctrl+Shift+R for what's due), with each card linked
  back to its page. Decks export to Anki or onto a page.
- **Any provider:** OpenRouter, OpenAI, Anthropic, Google Gemini, Mistral,
  Groq, DeepSeek, any OpenAI-compatible server, or a model running on your own
  computer with Ollama or LM Studio. API keys are kept in the system keyring
  (Windows Credential Manager, or GNOME Keyring or KWallet through
  `secret-tool`), with nothing extra to install, or read from an environment
  variable. Without a keyring, the app asks before saving a key in a private,
  unencrypted file. Keys never go in the settings file. Nothing is sent until
  you ask something.

### Changed
- **New selection look.** The dashed box with square grips is gone. A selection
  now has a light tint in your accent colour, with bold corner brackets to
  resize it and short ticks on the edges. The grips are bigger targets for a
  pen or finger than they look. The rotate knob sits below the selection.
- **Ctrl+V pastes canvas copies under the pointer,** instead of just beside
  the original. That works across pages too.
- **A tidier toolbar.** Paper size and background share one Layout button,
  Img and PDF became one + button, and the "Width" label is gone (it's the
  slider's tooltip now). The bar needs about 300 px less before anything
  folds into ⋯.
- **− and + beside the width slider** change the width one step at a time
  (hold to keep going), and the slider no longer spreads out across a wide
  window.
- The settings for assistants over MCP moved from Features to the new AI page.
- A selected line, arrow or curve is grabbed by its ends: drag one end and the
  other stays put. Rest near level or upright and it locks there; hold Shift
  for 15° steps.
- A shape you have just snapped with the pen no longer springs back to its
  original size and angle when you bring the pen back to where it started.
- Stretching a line or arrow you have just snapped with the pen keeps its
  start where you drew it, instead of growing both ways from the middle.

### Fixed
- Ctrl+B, Ctrl+I and Ctrl+U take bold, italic and underline back off text
  selected right to left, as the toolbar buttons already did.
- Year in Ink thumbnails of infinite pages show the writing, not blank paper.
- Dragging in the sidebar is saved again. A page dragged into another section
  or subsection, a section dragged onto another to nest it, and a reordering
  used to look done but were back where they started after a restart.

## [0.16.0] — 2026-09-28

The Windows build has not been tried with a pen yet.

### Added
- **Links in PDFs work.** With the select tool, tap a link on a PDF page to
  open it in the browser, or — for a table of contents entry, a citation or
  a figure reference — to scroll to the spot on the page it points at. Web
  addresses printed as plain text count too. Hovering shows where a link goes,
  and right-clicking one offers to open it or copy its address. Every other
  tool still writes straight over links, and dragging from a link still
  selects or moves as before.
- **Penultimate runs on Windows.** Each release has a Windows download: unzip
  it and run `Penultimate.exe`, with nothing else to install. It has not been
  tried with a pen yet.
- **A Linux download that needs no installing.** Each release also has an
  AppImage for any distro as new as Ubuntu 22.04: make it executable and run
  it. It offers once to add itself to the applications menu, and the entry
  follows the file if it is moved.
- **Downloads come with everything.** Dictation, handwriting search and
  assistant access work in the Windows and AppImage builds without installing
  any packages: the only step left is the model download, which the app offers
  when it is first needed, and "Add to Claude Code" works there too. On Linux
  the microphone uses the system's PortAudio; if that is missing, the
  dictation card names the package to install.
- **Downloaded copies keep themselves current.** In the Windows and AppImage
  builds, Help & About checks GitHub for a newer release. The AppImage
  downloads it and restarts into it; the Windows build opens its download
  page.
- **Page templates.** Right-click a page ▸ Template to save it as one (just
  its paper and background, or everything on it too), start a new page from
  one, or rename or remove one. A section can start its new pages from a
  template, and its subsections follow unless set to plain pages; the daily
  page can use one too (Settings ▸ Canvas). `{{date}}`, `{{weekday}}`,
  `{{section}}` and `{{n}}` in a template are filled in on each new page.
  Notebooks start with four: Lecture, Revision sheet, Q&A and Project.
  Assistants can list templates and make pages from them.
- **A Glass setting.** Appearance ▸ Glass picks how much of the page shows
  through panels, menus and dialogs: Clear, Frosted as before, or Dense for
  reading over busy notes.
- **Pen buttons you can choose.** Writing ▸ Pen buttons picks what holding
  the eraser or a side button switches to: eraser, select, highlighter,
  laser, pen, or nothing.

### Changed
- **The guided tour is rewritten by hand.** It now mentions redo with Ctrl+Y,
  Tab to step through an equation, what the two pen buttons do by default,
  and the minimap and bottom toolbar while presenting.
- **Settings are easier to find and read.** Six pages instead of ten:
  Appearance, Writing, Canvas, Features, Saving & Sharing, and Help & About.
  Each setting is a row with a line saying what it does, and on a narrow
  window the categories become a list you tap into. The graph plotter, graph
  view, presentation and Year in Ink moved to the command palette (Ctrl+K).
- **One Print or Export entry.** Export and Print on pages and sections are
  one menu entry, and PNG, SVG and web page sit beside PDF in its destination
  list instead of hiding in the save dialog's file types.
- **Brackets in equations grow and nest.** A pair of brackets grows to fit a
  fraction or anything else taller than a line, even with an exponent on the
  closing bracket, and each pair stands taller than the pairs inside it, so
  `((a+b)c)` reads from the outside in. Ordinary brackets keep their size.
- **Subscripts and superscripts stack on one base.** Typing `O_2^+` puts the
  charge above the 2, the way LaTeX reads it, instead of raising it off the 2.
  `O^+_2` works the same way. A second `^` inside a superscript still nests,
  as in `e^{x^2}`.

### Fixed
- **Hold-to-snap works with a pen.** Holding the pen still at the end of a
  stroke to turn it into a clean shape nearly always did nothing with a
  stylus, though it worked with a mouse or trackpad: a pen reports its
  position so often that the stroke came out as a single point before any
  shape was looked for. Long thin boxes also snap to boxes now instead of
  ellipses, and an arrow whose head has one steeply drawn side still snaps to
  an arrow.
- **Editing presentation frames no longer crashes the app.** Zooming in while
  the frames were shown, then closing them or deleting one, could make the
  next redraw of the page close Penultimate without a warning.
- **The Linux installer finishes on a fresh system.** When Python 3.12 was not
  there yet, it installed it and then stopped for want of it. On a minimal
  Ubuntu or Mint it now installs the three X11 libraries the window needs.
  `--yes` no longer halts at pacman's own question on Arch, and a Python too
  old to use (Ubuntu 22.04, Mint 21) is named along with what to do instead.
- **LaTeX pasted into an equation reads as it was written.** Spacing like
  `\,dx` and `\quad`, `\mathrm{d}`, `\text{if }`, `\operatorname{sgn}`,
  `\dfrac`, `\binom`, escaped `\{ \}` and `\%`, and sizing like `\Big(` used to
  come out as stray commas and command names. The `$…$`, `\(…\)` or `\[…\]`
  around a copied formula is dropped too. A matrix copied with an empty last
  row keeps it.
- **Selecting PDF text no longer breaks the select tool.** Once a PDF card
  redrew itself with text selected on it, every later click, tool switch or
  change of select style raised an error until the app was restarted.

### Performance
- **The app opens in about half the time.** With handwriting search on, the
  window used to wait while the handwriting model was found and opened; it now
  comes up first and handwriting search starts a couple of seconds later.
  Spelling dictionaries load when spell check is switched on, not for every
  text box at launch.
- **Typing in a long text box stays quick.** A keystroke redraws the line it
  changed rather than the whole box, so a box full of formulas and prose types
  as fast as an empty one. That holds inside a formula too, and in a box that
  widens as you type.

## [0.15.0] — 2026-09-24

Tested on Fedora 44 only.

### Added
- **Present on a second screen and keep the pen.** With a second screen plugged
  in, the room gets the slide fullscreen and without any chrome, following each
  flight and zoom and showing ink and the laser as they are drawn. The laptop
  keeps the canvas to write on, with a strip beside the slide: the clock, where
  you are in the deck, the next slide and your speaker notes, typed in the
  presentation panel. A mirrored screen does not count as a second one, and
  plugging a screen in or out mid-talk moves the room's view with it.
- **Undo and redo say what they will do, and can jump several steps.** The
  arrows' tooltips name the next step, such as "Undo erase 3 items". Holding or
  right-clicking either arrow lists the steps behind it, and picking one goes
  straight back, or forward, to it.
- **Restyle what you have selected from the toolbar.** With ink selected, the
  colour and width controls recolour and resize it; with text boxes selected, the
  text colour and a size menu do the same for them.
- **The highlighter marks typed text.** Switch the highlighter's menu to **Text**
  and drag across the words to mark. `Ctrl+H` highlights the selected words, or
  the text boxes you have selected.
- **Text colour has an Automatic choice.** Text with no colour of its own is drawn
  dark on a light page and light on a dark one, but picking any colour, black
  included, used to fix it for good. **Automatic**, first in the text colour menu,
  returns the selected text, or what you type next, to the theme's ink. Notes
  saved with an explicit black stay black; select them and pick Automatic.
- **Equations know more LaTeX.** `\iint`, `\iiint`, `\oint`, `\bigcup`,
  `\bigcap`, the set, logic and ordering relations (`\supseteq`, `\wedge`,
  `\ll`, `\perp`, `\mid`…), `\implies`, `\iff`, the dots, angle brackets,
  floor and ceiling, and short spellings like `\le` and `\ne` all type and
  parse. `\sin`, `\log`, `\lim` and the other function names are set upright
  with a thin space after them, and have their own palette tab.
- **Your year in ink.** A look back at a year of writing, a card at a time: how
  far your pen travelled, a calendar of the days you wrote and a strip of the
  hours you wrote at, the busiest page of each month, your colours and how hard
  you press, the longest stroke and the longest sitting, and what you typed. It
  covers every notebook on your list, says which ones went into it, and names any
  it could not reach instead of quietly counting less. Nothing new is recorded to
  make it — every stroke already knows when it was written — so it works on
  everything written before today, and it is worked out on this device and never
  sent anywhere. Open it for any year with ink in it from **Settings → Tools →
  Year in Ink** or the command palette; in January it offers last year, once.
  Any card saves as a picture.
- **Rehearse a talk before you give it.** **Rehearse**, beside Present or on
  `Ctrl+F5`, runs the talk with a clock in the corner: the time on this frame
  against the time it was given, and the whole run so far. Time is counted per
  frame, so going back to a slide adds to that slide, and `P` pauses the clock.
  At the end a card lists every frame's time and how the run compares with the
  length you planned. **Use these times** makes them the plan — each frame keeps
  its time and the talk's length becomes their sum.
- **Rearrange the toolbar by dragging a tool.** Hold a tool icon for a moment and
  it lifts out of the row and follows the pointer; the icons it passes spring out
  of its way, and letting go drops it into its new place. A quick click still just
  picks the tool. The order is remembered, right-clicking any tool offers **Reset
  tool order**, and each shortcut stays with its tool wherever it sits.
- **Paste a screenshot or a copied file straight onto the page.** `Ctrl+V` on the
  canvas now pastes whatever was copied last: a screenshot or a picture copied
  from another app lands under the pointer as an image, and images or PDFs copied
  in a file manager arrive as though they had been dropped there. Strokes and
  boxes copied on the canvas still paste as before, unless something newer was
  copied after them. The same thing can be pasted as often as you like, and a
  repeat without moving the pointer steps down and right of the copy before it
  rather than hiding underneath it. Insert Image, Insert PDF and the custom
  background picker also open in the folder the last file came from, including
  after a restart.
- **Hover a page's title to see when it was made and last edited.** Today's times
  read as a time of day, this week's by weekday, older ones by date, with the year
  once it is not this one. Only a real change moves *Edited* — writing, drawing,
  renaming the page, changing its layout or restoring an older version; opening a
  page, or changing the notebook around it, leaves it alone. Pages saved before
  this show when their file was last written, a duplicated page starts with fresh
  dates, and the assistant connection reports the same edit time.

### Changed
- **PDF text is selected with the select tool's "PDF Text" mode only.** Every tool
  used to grab the words in a PDF, so the text tool could not place a box on them
  and a lasso could not start there. Now only **PDF Text** in the select dropdown
  selects PDF text (drag, or double-click for a word); off the text it works like
  Rect, and every other tool writes straight over the page. The highlight is one
  even band per line instead of a box around each letter, `Ctrl+C` copies it, and
  the PDF's right-click menu gains **Copy Selected Text**.
- **Pages open where the writing starts.** An Infinite or A4-Infinite page opens
  with its title near the top of the window, rather than centred on its origin or
  wherever the last page had been scrolled to. A Semi-Infinite page opens at its
  top-left corner and stops there: its corner stays in the window's corner at
  every zoom.
- **Equations set closer to how TeX does.** Single letters are italic, a typed
  hyphen is drawn as a minus sign, and big operators sit on the maths axis at
  inline size, with their limits beside them instead of stacked above and below.
- **A picked black or white pen stays that colour.** Pure black and white are
  theme ink, drawn light on a dark page and dark on a light one, so a white chosen
  on purpose on a light page came out black. A colour picked from the palette now
  keeps the colour it was picked as.
- **A finger pans and pinches under every tool.** Select, Text and the laser used
  to treat a finger as a mouse, so a hand resting on the screen lassoed, dropped
  text boxes or pointed. Those belong to the pen, mouse and touchpad now, and a
  finger navigates whatever tool is in hand.
- **A stylus side-button selection keeps what it caught.** Selecting with the side
  button no longer lets go the moment the tip lifts: if the hold caught something,
  the selection and the select tool stay so you can move it, and putting it down —
  Escape, or a click on empty canvas — goes back to the pen. A hold that caught
  nothing springs straight back.
- **If the notebook you had open is gone, launch opens a recent one.** When the
  last notebook had moved or been deleted, launch asked where your notebooks are,
  and cancelling that pointed the app at an empty default folder. It now opens the
  next notebook on the recent list, and only asks when none of them can be found.

### Fixed
- **Highlights, spelling marks and recolours no longer vanish.** Highlighting words
  in a text box, or turning on the spell checker, could leave the box drawn without
  the change, and recoloured text or ink showed its old colour while the eraser was
  held.
- **Return always starts a new line.** On a reopened note, Return on an empty line
  did nothing. A list's bullet or number now takes the size, font and colour of its
  line's text, so resizing a line no longer leaves an oversized marker sitting low
  beside it; notes saved before this are repaired when they load. Text typed right
  after an equation no longer inherits the equation's formatting.
- **A text box wider than its page stays where you put it.** It jumped to the left
  edge on the next keystroke. New boxes, pastes and inserted pictures are still
  placed on the paper; after that, one bigger than the page is left to overflow.
- **An open panel holds the canvas still.** With the settings window or another
  panel open, the wheel, a touchpad pinch, fingers and the zoom keys no longer move
  the page behind it, which is also what made zooming there lag. A tap beside the
  panel dismisses it instead of panning.
- **Restoring an earlier version no longer leaves a phantom sync conflict.** The
  next save took the restored page for another device's copy and parked a
  conflict beside it.
- **A search with a leading space highlights its match on the page again.**
- **Menus open again, and a deleted notebook reaches the trash.** Two more calls
  that PySide6 answers differently from PyQt6: every menu's reveal animation
  raised the moment it drew, and deleting a notebook raised after the folder had
  already gone to the desktop trash, before the notebook list heard about it. A
  finger lifted off the canvas was still counted as down. Closing the window while
  an update check or a publish was still running no longer ends in the crash
  dialog either.
- **A page with edges keeps its paper in the window.** Scrolling sideways past an
  A4, A5, Letter or Legal page, or an A4/A5 column, could still show most of a
  window of blank past the edge once zoomed in, because the allowance was added on
  top of the space already around the paper. It is now the same small slice of the
  window at every zoom — on a pane 800 px wide, 242 px past the edge where it used
  to be up to 682. Those sheets stop the same distance past their top and bottom,
  Semi-Infinite pages stop at their top and left edge and run on to the right,
  and the A4/A5 columns stay open at the top where their pages can hold writing.
  Zooming with the pointer over blank canvas past an edge stops at the edge.
- **An inserted PDF stays put when the page format changes.** Switching a page to
  a smaller format moved every PDF and picture on it to fit the new paper and saved
  them there — a little further each time. Opening a page no longer moves anything
  on it; only a newly inserted card is placed onto the paper. Switching page,
  undoing or changing the format within half a minute of opening a page with a PDF
  on it could also bring up the crash dialog, and no longer does.
- **An equation keeps its line's spacing.** A line holding an inline equation such
  as λ or x₁ came out noticeably taller than the plain text around it, because
  every equation was centred and got as much room below as above. An equation no
  deeper than the text now sits on the baseline and leaves the spacing alone; a
  superscript only adds room above, and fractions and sums are still centred. Notes
  written before open with the new spacing, and opening them does not count as an
  edit.
- **Icons stay sharp on high-density screens.** The tool, colour and fullscreen
  icons in the toolbar, and the dots in the graph's legend, were painted at one
  pixel per point, so a screen with more pixels than that stretched them and every
  edge came out soft. They are painted at the screen's own density now.
- **Two fingers pan instead of zooming.** Panning with two fingers could zoom in or
  out instead, most often with the pen held in the same hand: while the pen is in
  range the canvas ignores fingers, and right at the edge of that range it kept
  dropping in and out, each gap letting a second, zoom-only pinch handler take a
  frame. That handler is gone. A test pan that used to end at 47% zoom now stays
  at 100%.
- **The tool cursor stays on the canvas.** Dragging from the page onto the toolbar
  left the pen or eraser cursor over the whole window, and most panels over the
  canvas showed it too. They show the normal pointer now.
- **The page title lines up on a Semi-Infinite page.** It sits on the left with the
  tags and links under it, rather than floating in the middle of the page, and its
  underline and click area go with it.

### Performance
- **Launching costs about half the processor it did.** numpy's maths library
  started a worker per core at launch, each spinning for a tenth of a second
  before it slept: about 2 s of CPU every time the app opened, for a pool nothing
  uses.
- **Typing in a long text box with equations is faster.** Each formula is laid out
  once rather than on every keystroke and repaint.
- **A zoom burst costs a third of the processor it did.** While you zoom, the
  canvas shows a rescaled copy of the last real frame until the zooming stops.
  Rescaling it smoothly spread the work over five cores of this machine to save
  a millisecond; it is now done the cheap way on one. A zoom step costs about
  4.5 ms of processor instead of 11.8, and interleaved scrolling and zooming
  3.2 ms a frame instead of 10.9, at the price of a fractionally blockier
  picture for the tenth of a second before the page is drawn properly again.
  `PENULTIMATE_ZOOM_PREVIEW_SMOOTH=1` brings the old one back.
- **Typing stays quick on an inky page.** Typing in a text box redrew the whole
  page, every stroke included, on each keystroke and each blink of the caret. It
  now redraws only the box. On a page with 2,000 strokes a keystroke costs about
  12 ms instead of 19.
- **Opening a notebook no longer reads the ink in it.** A page is opened lazily:
  the notebook only wants its title, its dates, its tags and links, and reaches
  for the drawing itself the moment you turn to it. But finding those few fields
  meant parsing the whole file — every stroke of every page, built into memory
  and dropped again a line later. Those fields are all written before the
  drawing is, so reading now stops where the ink starts. On a notebook of 180
  heavily-inked pages (270 MB) that is 3.1 seconds down to 0.15. The same saving
  applies to listing sync conflicts. A file not in that shape, or a half-written
  one, is read the old way or refused exactly as before.
- **Storing a version no longer stops the app for a moment.** A history snapshot
  keeps page files whole and files them under a uid and a title, but it read
  every page twice to do it — once for the bytes it keeps, once more to parse the
  whole file for those two fields — on the thread drawing the window. On the same
  notebook that was a three-second freeze every history interval, and is now
  0.14 s.
- **A page arriving from another device is read by its header.** Noticing an
  arrival asks every page in that section what it is, and each answer used to
  cost the whole file; it now reads the first 64 KB and the last byte. Small
  when the folder is in memory, much less so when it is on a slow disk or a
  network share — which is exactly where a synced folder tends to live.
- **The page is no longer painted twice over at the zoom you write at.** Once
  the sheet fills the window, the workspace colour behind it and the sheet's
  drop shadow are two whole windows of paint that the page itself then covers
  completely. They are skipped when nothing of them can show, which is most of
  the time you are writing. With one more saving on every stroke the canvas
  draws, a full repaint of a busy page — what a pan step, a zoom step or an
  eraser stroke costs — is about a seventh quicker, and every pixel of it is
  identical to before.

## [0.14.0] — 2026-09-10

### Added
- **Sections live inside other sections.** Right-click a section for **New
  Subsection**, or **Move Section** to nest one somewhere else; the move that
  would swallow a section into its own subsection is refused, by the drag cursor
  and by the menu. Deleting a branch takes what is inside it, outermost first,
  so nothing ends up buried in the trash under a section that has already gone.
  Folders on disk stay flat and another device merges the nesting like any other
  field, so a subsection is found, saved, renamed and synced by exactly what
  already did those things.
- **Your notebooks are a list, not one folder at a time.** The app used to
  remember exactly one, so keeping a school notebook, a journal and a pile of
  personal notes meant finding each in a file dialog every time. Every notebook
  you have opened is now on a list hanging off the sidebar's title — the name of
  the notebook you are in is the way to every other one. They are listed by their
  own titles rather than folder slugs, newest first. A notebook on a drive that
  is not plugged in stays on the list in italics rather than quietly vanishing
  from it, which is what a laptop away from its desk would otherwise do to the
  whole list every time; click one anyway and it offers to take it off.
- **An assistant can change what is already written.** The MCP server could only
  ever add — a new page, or paragraphs on the end of one — so a note it got
  wrong had to be written again underneath. It can now swap a run of words for
  another: quote the words as the page reads them back and say what should stand
  there instead. Everything the edit does not cover is left exactly as it was, so
  a correction inside a heading stays a heading and the emphasis either side of
  it survives. It will not write over an equation, act on words written twice on
  the same page, or take half of one paragraph and half of the next. Read-only
  under **Settings → Assistants** still means read-only, and every edit is
  snapshotted on both sides, so what it replaced stays one **Restore** away.

### Changed
- **Built on PySide6** rather than PyQt6. No feature differs; it is the binding
  that lets the app pick its own licence rather than inherit one, and the only
  one with an Android path.
- **The app has a licence** — GNU GPL, version 3 or later. See `LICENSE`.
- **Deleting a notebook is the delete that asks properly**, and deleting a
  section is an ordinary confirm again. A section goes to Recently Deleted and
  comes back out of it; a notebook is the thing that *holds* that trash, so there
  is nothing underneath it to catch the fall. A notebook now needs two boxes
  ticked and its name typed, and it goes to the desktop's trash rather than being
  erased — your file manager can still get it back even though this app cannot.
  A section's confirm says how many pages go with it and how long the trash will
  hold them, read off the retention setting rather than assumed.
- **The sidebar's right-click menus read in the order you reach for them.**
  Rename is near the top of a page's menu instead of under a submenu;
  **Delete Empty Sections…** has moved off all three menus onto the blank-space
  one, and only appears when there is something to sweep; both move submenus are
  called **Move to**; and right-clicking a tab offers **Open Beside**, and
  **Close Others** / **Close All Tabs** beside **Close Tab**.

### Fixed
- **A snapped shape stays snapped.** Holding the pen still locked a shape in and
  then lifting the pen put the squiggle back. Ink also stops going missing in
  three places it could be interrupted: putting the pen down a second time before
  the first stroke ended, switching tools mid-stroke with a side button, and a pen
  crossing over the toolbar or a panel — each left the stroke on screen but in
  nothing, so it could not be undone, erased, selected or found after a reload.
  The countdown ring is made to be watched now: it closes fully, holds shut for a
  moment rather than vanishing the instant the shape lands, and turns a short
  sweep while recognition is thinking instead of sitting there as a bare circle
  that looked like it had given up. Letting go of Shift no longer stands
  hold-to-snap down for the rest of the stroke.
- **The app opens in a moment again, not in a few seconds.** Launch took three and
  a half seconds before the window appeared, and all of it was the trash: a
  trashed section holds every stroke of every page it had, and opening the
  notebook read all of it twice over to learn a title and a date from each entry.
  Those live in the first few hundred bytes of the file, so that is all that gets
  read now. Startup is about a quarter of a second, and listing or emptying the
  trash is a millisecond rather than nearly two seconds.
- **Logging out no longer costs you the last page.** A logout, a reboot or
  `systemctl --user stop` sends SIGTERM, which went unanswered: the process ended
  where it stood and whatever had been drawn since the last autosave tick went
  with it. Ctrl+C in a terminal was the same story. Both are an ordinary close
  now — pages written, session and window geometry remembered, quit snapshot
  taken. A session shutdown is the one close that does not stop to ask, since
  there is nobody at the screen to answer; sending a second signal gives up on
  the orderly close, so a wedged window still answers Ctrl+C twice.
- **Switching notebooks writes the one it is leaving.** Opening another notebook
  replaced the one in memory outright, so anything done in the thirty seconds
  since the last autosave tick had nowhere left to be written from.
- **A heading is the size you wrote it at.** Qt's HTML reader tags `<h1>`–`<h6>`
  with a font-size *adjustment* that overrules the size written on the run, so a
  title typed at 32pt reopened at 18, and pressing Return out of a reloaded
  heading typed the next line at 9. The adjustment is dropped wherever a size was
  actually written down. The assistant server sizes its own headings off your text
  size now, rather than a hardcoded 11pt.
- **A right-clicked row says that it is the one.** Right-clicking a page in the
  sidebar highlighted nothing — the menu's grab takes the hover off the row the
  instant it opens — so the menu looked like it was about a page you had not
  clicked. The row a menu is acting on keeps its highlight for as long as the menu
  is up, in the tree and in the open-tabs list.
- **An empty section animates again**, when opened from a page rather than only
  from another empty one.
- **Esc closes a panel the first time.** Recently Deleted, Page History, Settings,
  Shortcuts and the history settings put themselves on screen without taking the
  keyboard, so Esc went to the canvas and the panel sat there until you clicked
  inside it. Closing one panel and opening another was the version of this that
  looked like waiting: the first one's fade handed the keyboard back to the canvas,
  off the panel that had just arrived.
- **The paper-size and background-style pickers work again**, and right-click
  menus stop piling up behind the page. Both were silent consequences of the
  binding change above.
- **A page with edges keeps only the slack it needs.** A4, A5, Letter, Legal and
  the columns that repeat downwards no longer scroll a whole empty screen off each
  side — only what an anchored zoom needs to land.
- **A frame dragged towards the edge of a page takes the canvas with it**, so a
  presentation can always reach the frame it has to show.
- **Renaming a notebook asks in a glass prompt**, and the folder on disk keeps the
  name it has — which is what the recent list and any sync client know it by.
- Smaller things: the burger card no longer grows a gap when a notebook leaves its
  list, the sidebar title's hover is a pill rather than a square band, the notebook
  switcher no longer repeats **Open Notebook…** and **New Notebook…** from the
  burger menu, and the dots in the app icon are evenly spaced.

## [0.13.0] — 2026-08-31

### Added
- **Import notes from another app.** The importer asks which app the notes are
  coming from and whether you have one file or a folder of them, and reads the
  lot in one pass — every `.xopp` under a folder however deep it sits, with the
  folders they were filed in becoming the sections they land in. Importing no
  longer replaces the open notebook: the notes arrive beside what is already
  there, which is the only shape in which importing a folder of hundreds of
  files means anything. A file that cannot be read is stepped over and named
  in the report at the end, because half a folder is still worth having.

  Xournal++ notes bring much more across with them than they used to. Pressure
  is read off the per-segment widths so a stroke keeps its weight, highlighter
  strokes stay highlighter, the paper style and the page size come over, and a
  PDF background becomes the page's PDF — a set of lecture notes annotated over
  a slide deck arrives as the deck with the annotations on it, rather than the
  annotations alone.
- **Every command in the palette wears its own icon.** `Ctrl+K` drew one
  picture per family, so all six editing commands — undo, redo and the three
  list styles — turned up under the same undo arrow, which is a strange thing
  to see beside "Bullet list". Every row carries its own glyph now, drawn in
  the same monoline hand as the toolbar's tools, and where the app already had
  a mark for something it keeps it.

### Fixed
- **Zoom follows the pointer in both halves of a split.** `Ctrl`+wheel zoomed
  about the middle of the pane rather than the point under the cursor, so the
  thing you leaned in to read slid off to one side. Two causes, both of them
  worst in a half-width pane. The zoom was asking Qt where the mouse was, and
  Qt answers that with the last position a *mouse move* reached the canvas —
  which is nowhere at all for a pane the split has just made, and stale for
  anyone with a stylus in hand, since a pen's moves come down a different
  wire. And a page with room to spare around it could not be moved off-centre
  at all: a canvas showing its whole page has nothing to scroll, and anchoring
  a zoom is precisely a matter of scrolling. Each canvas now anchors on the
  position the wheel itself arrived at, and keeps a window's worth of room
  around the page to do it in — so zooming toward a corner works on a page
  that fits, which is most pages when the window is split.
- **The presentation panel opens showing what the page holds.** `Ctrl+Shift+P`
  came up blank on a page that already had frames, and an inserted PDF was
  never offered **Frame each page** — the offer only appeared once you had
  drawn a frame by hand and deleted it again. The panel was being filled in
  before it was on screen, and filling a panel that is not up does nothing.
- **Settings and page clicks no longer wait on GitHub.** Opening Settings or
  clicking a page asked the GitHub CLI who was signed in, on the same thread
  that draws the window — a network round-trip, so a third of a second of
  nothing happening for one line of text on one settings page. It is asked in
  the background now, and the Publishing page says it is checking until the
  answer arrives.
- **Drawing repaints the ink, not the whole window.** A stroke in progress
  asked for the entire view to be redrawn on every frame; it now names the
  region the ink actually moved through, which on a long stroke is a fraction
  of it.
- **One mistake no longer takes the window down with it.** An unhandled error
  used to end the process outright, which in a notebook means the last few
  minutes of writing going with it. The app writes the failure down, saves what
  is open, and says so once instead of vanishing.
- **The page-title autocomplete stops wearing a dark card on light paper**,
  and a failed autosave is said out loud rather than printed where nobody
  looks.

## [0.12.0] — 2026-08-29

### Added
- **`Ctrl+F` finds your handwriting.** Search has only ever known about typed
  text, which in a notebook you write in by hand is most of a search that
  cannot answer. Switch on *Settings ▸ Tools ▸ Experimental ▸ Handwriting
  search* and it reads through the notebook a page at a time, in the
  background and only while you are not busy; from then on a search finds the
  words you wrote as well as the ones you typed, and jumps to the line.
  `Ctrl+Shift+C` copies selected handwriting to the clipboard as text.

  Reading happens on your machine. The first use asks before fetching a 77 MB
  recogniser — with the size on the button, rather than a silent download the
  moment you switched it on — and nothing is sent anywhere after that. It
  reads fifty languages, so a page in French or German is as findable as one
  in English. A page of twenty lines takes about a second, the Tools page
  counts them off as it goes, and quitting halfway costs nothing: it picks up
  where it stopped.

  **Your ink is never touched.** What the recogniser reads goes into `.index/`
  beside `.trash/` and `.history/`, and not one stroke is rewritten — this is
  search, not transcription. It is a small model reading handwriting, so it
  will get words wrong, and searching allows for that: a query still finds a
  line it spelt a letter or two off, and the result says so. Because the index
  lives in the notebook folder it syncs with it, so reading a notebook on one
  machine lets every other one search the handwriting without repeating the
  work. `pip install -e '.[ocr]'` gets the packages, and the card that appears
  when they are missing hands you that command.
- **Run anything by name.** `Ctrl+K` opens one field over the canvas that
  reaches everything you can *do*: every command in the shortcuts list, the
  notebook actions that live behind the ☰ menu, and every page of settings,
  each with a glyph for the family it came from. It is a filter over what the
  app already has rather than a second list to keep in step, so a command you
  have rebound, or one switched off along with its feature, reads here exactly
  as it does everywhere else. Pages are deliberately not in it — `Ctrl+F` and
  the sidebar find those, and putting them here would mean typing a page's
  name and being offered a way to delete it.
- **Two pages side by side.** `Ctrl+\` splits the canvas in two, and Ctrl+click
  on a page in the sidebar — or right-click ▸ **Open Beside** — says what goes
  in the other half. Both halves are real canvases: you write, select and zoom
  in either, each keeps its own place on its own page, and the one you last
  pressed in is the one the toolbar drives, with a hairline of accent along its
  top saying which that is. A fixed-size sheet is fitted to the half it lands
  in, so you get two whole pages rather than the middle of each. The seam is
  not a wall either — select ink, text or a picture and drag it across into the
  other page, or copy on one side and paste on the other.
- **Publish your notebook as a website.** Export gains a *Web page* format, and
  **Settings ▸ Tools ▸ Publish…** puts pages on the internet as that same small
  site, hosted on GitHub Pages. A published page is layered rather than
  flattened — ink and pictures become one SVG, and the text boxes sit over it
  as real HTML — so a published note can be selected, searched, linked and
  translated instead of being a picture of itself. Where a browser breaks lines
  differently from the app, one setting paints the words into the picture
  instead: pixel-exact, no longer selectable, everything else the same.

  Because anyone with the address can read a published site, the scope is
  always asked for and the whole notebook is asked about twice, and
  **Preview…** builds the site and opens it locally so you can see exactly what
  would become public before any of it is. **Take it down** stops it answering.
  Signing in is left to the `gh` command-line tool, which already holds the
  token, so the app keeps no secret of its own; each publish replaces the site
  with a single commit, so a page you deleted stops being served and the
  repository stays the size of one site however often you publish. **Private
  repository** keeps the files the site is built from out of public view —
  which is worth being exact about, since Pages serves the built pages to
  anyone with the address either way, and will only serve them from a private
  repository on a paid plan.
- **A PDF can be presented as it is.** A page that is already a stack of pages —
  an imported PDF, or a note stacked out of sheets — offers to frame each one,
  so a deck can be imported and presented without drawing thirty frames by
  hand. Where those pages are cut is the same reading printing uses to decide
  where the paper folds. Presenting a long one turned up three more things: the
  map on `m` picks the grid that makes its thumbnails as big as will still fit
  instead of a fixed four columns, and numbers the pages in the corner where a
  title would shorten to nothing; slides the talk has not flown to yet are
  drawn rather than left saying *Loading PDF…*; and Delete lands on the next
  slide instead of on nothing, while Duplicate makes a frame the same size
  beside the one you picked.
- **The pen changes colour without leaving a presentation.** Annotating a slide
  only works if the ink stands out from what is under it, and the pen was stuck
  with whatever colour it carried into the talk — a red diagram could not be
  circled in anything but red. Hovering the pen already grew the island upward
  to offer its size; it offers the full palette in the same panel now, four
  across so the island standing on screen through a whole talk is no wider than
  before, and picking a colour takes up the pen if it was not already in hand.
  Like the in-run pen size, it is not written to settings: a colour reached for
  because one slide was dark is not a preference.
- **Drop a file onto the page.** An image or a PDF dragged in from a file
  manager lands where you let go, sized the way the Image and PDF buttons would
  have sized it, instead of having to be gone looking for through a file dialog.
- **A page's paper is on the toolbar now.** Changing a page from infinite to A4
  meant the hamburger, then Settings, then Page, then the picker — four steps
  for something you do while you are looking at the page. The same picker now
  sits on the toolbar next to the background one, which is the other half of
  the same thought. The two stay in step whichever you use, and on a narrow
  window the toolbar hands it to the **…** menu rather than dropping it.
- **Any text size, not just the seven on offer.** The list under the Text tool
  is six sizes now — a footnote, three for body text and two for headings —
  and **Custom size…** under them takes any number, in a small card that is
  the field and its two buttons and nothing else. A size off the list is not
  hidden away either: it rides that row wearing its own number, so the menu
  always says what you are typing at.
- **Fullscreen can reach the rest of the notebook.** `F11` used to take the
  sidebar away and the strip that summons it back, leaving `Ctrl+Tab` through
  already-open pages as the only way to move — and no way at all to another
  section. The strip stays on the screen edge now: one click brings the
  notebook in, picking a page sends it away again, and the floating toolbar
  steps aside instead of sitting on top of the list. `F9` does the same from
  the keyboard, and it is rebindable like every other shortcut.
- **Penultimate tells you when there is a new version.** It looks once a day in
  the background, and when something is waiting a dot appears on the ☰ button —
  nothing interrupts you, and nothing is ever installed without being asked for.
  **Settings › About** is where it lands: what you are running, where it is
  installed, and what the new version would bring, listed change by change
  rather than counted. One **Update and restart** saves your work, closes the
  app, updates it and opens it again. Your notebooks are stored outside the app
  folder, so updating never touches them. The daily check can be switched off,
  and `penultimate update` in a terminal still does the same job.

  The button is offered only when it would actually work. A copy with
  uncommitted changes in it says so instead, rather than quitting to apply an
  update that would then refuse to apply.
- **Your notebook can be handed to an AI assistant.** `penultimate-mcp` serves
  the workspace folder over MCP, so Claude, Cursor, Zed or anything else that
  speaks it can look something up in your notes, search them, and write a page
  or a paragraph back. It is a separate program you start yourself, the app
  does not have to be running, and nothing leaves the machine on its own. It
  can create pages and add to them; it cannot delete, move or draw, and it
  reads only typed text — handwriting is counted, never transcribed. A note it
  writes arrives the way another device's edit does, so an open app picks it up
  by itself. `pip install -e '.[mcp]'`, then point your client at
  `penultimate-mcp`; the README has the details.

  **Settings › Assistants** is where it is switched on, and until it is, the
  server refuses everything with a sentence saying so — a config file
  mentioning your notebook is not the same as you agreeing to it. The same page
  has a **Read-only** switch for looking without touching, says which notebook
  would be served, and sets a client up for you: one button adds it to Claude
  Code, the other two put the command or the config on your clipboard.

  **Nothing an assistant writes is anonymous.** Every edit it makes is
  snapshotted on both sides, so **Page History…** shows the version it left —
  tinted, and labelled *From an assistant* — with the state it replaced sitting
  right underneath, one **Restore** away. That happens whatever your history
  interval is set to, for the same reason the app snapshots before a bulk
  delete: it is a change you did not make.

  **It can file and cross-reference, too.** Alongside reading and writing, an
  assistant can put `#tags` on a page, link one page to another or to a whole
  section — the same chips you add by hand under a page title — ask which pages
  point *here*, and list everything carrying a tag. So a term's notes can be
  filed and cross-referenced into a graph you then walk in `Ctrl+G`.
  Connections are the one thing it can take off as well as put on: they are an
  index over your notes rather than notes, one click restores any of them, and
  a linker that cannot correct itself only makes a mess. Nothing else it does
  removes anything.

  **You can keep typing while it writes.** A note landing in the page you are
  working on is merged into what you have written, instead of being set aside
  as a conflict copy for you to reconcile afterwards — which is what used to
  happen, in the one situation where the two edits could not possibly clash.
  Sitting there working alongside an assistant is now the ordinary case rather
  than the one that costs you something. Anything else moving underneath at the
  same time — a stroke drawn on another device — is still a conflict, and is
  still kept.

  **And you can see what it wrote.** New lines are marked with a slim bar in
  the margin beside them, the way a shared document marks a change: nothing
  flashes, and no words move under your eyes. There is no timer on it, either —
  the bar stays as long as it takes you to notice, and goes when you next edit
  that page. **Settings › Assistants** says whether one is connected right now,
  and when the notebook was last used — which outlives any one connection,
  since clients restart their servers freely and that says nothing about your
  notes.

### Fixed
- **Clicking a text box puts the caret in it.** With the text tool up, a click
  on a box you had already written started a *new* box on top of it, and only a
  second click got you inside — which is most of why typed notes felt
  uneditable. And *which* box a click meant was settled by whatever happened to
  be on top, so a stroke drawn across the words, or a wide box added after a
  narrow one, took the click instead. Containment decides it now — the box you
  pointed at, and the smaller one where two overlap — and the text tool, a
  double-click with select up, and the canvas's own routing all give the same
  answer, rather than three that disagreed at the edges.
- **The page title no longer swallows clicks across the width of the page.**
  The heading is centred inside a box as wide as the page, and all of that box
  — nearly all of it empty — sat above the canvas taking presses. A text box
  that crossed the title's band went half uneditable for no visible reason. The
  title claims only the words it paints now, plus enough room to stay easy to
  hit.
- **A click on a floating panel no longer draws on the canvas underneath.**
  Pressing on the search results or the history list let the press fall through
  to the canvas, which took it for drawing: the ink went down under the panel
  where nothing showed it, then appeared out of nowhere the moment the panel
  was closed.
- **The ruler's angle can be read on a dark theme.** The degrees beside the
  rotation handle, and the protractor's own reading, were drawn in near-black
  whatever colour the page was — so on a dark theme you were turning the ruler
  by feel. They take the page's own text colour now, like everything else
  written on it.
- **Long page titles in the graph get an ellipsis.** The label was cut at 22
  characters, which says nothing about how wide those characters are: anything
  still too long for its circle was clipped, losing letters off both ends.
  Titles are trimmed to what the circle can hold.
- **Dialog buttons no longer lose the ends of their labels.** A button with a
  long label — "Publish everything", "Take it down" — was clipped rather than
  widened, so a row of them silently dropped letters off each end. The card
  widens to fit its buttons now, and stacks them into a column when even the
  window is not wide enough.
- **The pen and marquee icons follow a colourway change.** Both glyphs are
  drawn in the live accent, but the toolbar only repainted its icons when the
  light/dark mode changed — so picking a new colourway left them in the old one
  until the next theme switch.
- **Print from the ☰ menu no longer locks the app up.** Choosing **Print…**
  brought up the "what would you like to print?" card while the menu it was
  chosen from was still open — and an open menu holds on to the mouse and the
  keyboard, so the card could not be answered, escaped or clicked away from.
  The only way out was to close the app, losing whatever was unsaved. The menu
  now closes when you pick something from it, as a menu should, and no card of
  ours will open with one still up.
- **A note written in by an assistant sits under the page's heading.** On an
  infinite canvas the heading is centred on the middle of the page while a
  written-in note started at a fixed margin to the right of it, so the two were
  visibly out of line — worse the longer the title. The heading and the text
  below it are now placed against the same axis on every page format, and on a
  fixed sheet that means the note is centred on the sheet rather than tucked
  against its left edge. Text already on a page is left exactly where it is.
- **Tab in the middle of a line no longer shoves the whole line.** Pressing it
  with the caret partway through a paragraph indented the entire block, moving
  the words you had already typed along with the ones you had not. It now moves
  only what follows the caret, which is what a tab has always meant; Tab at the
  start of a line still indents the paragraph, and Shift+Tab takes back either
  one. Bullets and numbered items are unchanged — Tab nests them wherever the
  caret is.
- **The voice assistant now tells you how to install it.** Opening it on a
  machine that has never had the voice extras said "Voice not installed" and
  stopped there — true, and no help at all. It now explains that the speech
  recogniser and the microphone binding are not part of the base install, shows
  the one command that gets them, and hands it to your clipboard so you can
  paste it into a terminal. Once they are there, the usual card offers the
  model download as before.
- **The colour swatch has left the toolbar for tools that have no colour.** The
  eraser, select and the laser pointer each showed a stroke colour that did
  nothing whatever you set it to.
- **The wheel no longer scrolls the page behind an open panel.** Flicking the
  wheel with search, history, the trash, shortcuts or settings open — the
  reflex, even when their list has nothing left to scroll — used to fall
  through and pan the canvas underneath, moving the page you were looking at
  and repainting the whole view to do it. Worse over the canvas beside the
  card than over the card itself: these panels are glass holding one blurred
  snapshot of what is behind them, so the page slid out from under a blur that
  stayed put. While one of them is open the canvas now holds still, wherever
  the pointer is; the panels you are meant to work on the canvas alongside —
  presentation frames, the in-run toolbar — are left as they were.
- **Deleting a section now takes the whole section to the trash.** A section can
  quietly own a second folder on disk — one left behind by a rename, or one a
  sync brought back. The notebook showed those pages as a single section, but a
  delete only saw one folder: it trashed those pages, left the rest on disk, and
  if the section was then deleted again the second entry overwrote the first
  with the pages it had never read. Deleting is now all-or-nothing, and what
  lands in the trash is everything that was on screen.

### Changed
- **Tooltips are the app's own now.** The platform's pale yellow label sat badly
  against a frosted toolbar, and Qt keeps a two-second window after showing one
  in which the next appears with no delay at all — so running the pointer along
  a row of buttons flashed a label under it at every step. They are drawn in the
  same material as the rest of the interface now, each one waits its turn, and
  none appear at all while a stylus is in use: a pen leaves the pointer parked
  where it last tapped, so the old ones woke up over a button the pen had long
  since left.
- **The graph and the plotter get a floating header rather than a bar.** A
  full-width strip with a hairline under it read as another program's chrome
  dropped into the window. It is one island hugging its own contents now, the
  way the toolbar and the sidebar are, over the same background the tools
  already open into.
- **The scrollbar is gone from the side of the floating cards.** Settings and
  its neighbours — shortcuts, the trash, page history, find, connections,
  presentation frames — scroll on the wheel and on a finger, and the groove
  pinned down their right-hand edge only read as a seam in the glass. The
  width it was holding goes back to the content. The notebook sidebar and the
  plotter, which are long lists you drag through rather than cards you read,
  keep theirs.
- **Installing now pins the versions the app was last tested against**, instead
  of whatever happened to be released that morning — a Qt point release has
  broken this app before. `./install.sh` uses `requirements.lock` by default,
  and `./install.sh --latest` goes looking for newer ones on purpose.

## [0.11.0] — 2026-08-10

### Added
- **Your notebook folder can go in Syncthing, Dropbox or Nextcloud.** A
  notebook was always a folder of small files — one per page — and it now
  behaves like one when something else is writing to it too. A page edited on
  another device appears here instead of waiting for a restart, and pages that
  arrive or disappear turn up in the sidebar on their own. Nothing is
  overwritten to make that happen: if a page changed on both machines, yours
  stays where it is and the other version is kept beside it rather than being
  thrown away for arriving second. You then get to decide between them: the
  copy appears in that page's history, next to the versions you can already
  restore and with the same thumbnail, so you can see both before choosing to
  keep it or throw it away. It is not one of your old versions and it does not
  look like one either — it sits under a heading of its own, **From another
  device**, above the **Earlier versions on this device** that make up the rest
  of the list, wears the accent colour, and is dated *Arrived* rather than with
  a plain time of day. **Copies From Elsewhere** at the foot of the sidebar
  appears when any are waiting and takes you to one. Copies left by Syncthing,
  Dropbox and Nextcloud are recognised too, so the ones those apps make on
  their own show up in the same place instead of only in the folder. Leaving a
  page also writes it now, so the last few seconds of work before switching
  pages are no longer waiting on the next autosave.

  Titles and ordering are the one thing that *is* merged, because there is no
  sensible way to ask which copy of a section title you meant. Rename a section
  on one device while the other reorders it and both changes survive; the same
  goes for reordering pages, hiding a section and the notebook's own name. It
  is done a field at a time — one you changed here is yours, one you did not is
  taken from whatever arrived — so nothing has to happen in a particular order,
  and neither device has to have been running at the time. Ink is still never
  merged: you keep one version of a page or the other, never a blend.
- **A voice assistant, if you want one.** `Ctrl+Shift+A` opens an orb that
  listens and types what you said in at the caret, and takes spoken commands —
  switch tools, move between pages, start a new one — through the same road the
  keys use, so there is one of each command rather than two. Recognition is
  local: nothing is sent anywhere, and the first use asks before fetching the
  speech model, with its size on the button rather than a silent 670 MB
  download the moment you opened the orb. While it listens, the strip under the
  words holds the last second the microphone heard, so a syllable is still
  there and fading rather than over the instant it was said — and an input that
  is muted or routed elsewhere says *Mic is silent* instead of sitting on
  *Listening…*. Off until you ask for it, under **Settings ▸ Tools ▸
  Experimental**.
- **3D surfaces in the graph plotter**, alongside cartesian, polar and
  parametric — also an opt-in, in the same place.
- **Settings has a window of its own.** The dropdown behind the burger had
  grown to every preference in the app, nine section headers deep in a narrow
  column you had to scroll to reach the end of. There is now a proper settings
  window — a category rail down the left (Appearance, Page, Pen & Stylus,
  Canvas, Behaviour, Tools, Saving, Help) and one topic at a time beside it, so
  a setting is somewhere rather than somewhere in a list.
- **A plainer interface, for anyone who finds the frosted one too much.**
  **Settings ▸ Appearance ▸ Interface** puts every panel, menu, dialog, popup
  and slider in the app onto a solid surface instead: an opaque fill, a
  hairline edge, tighter corners and a shorter shadow, over the same palette,
  the same accent and the same layout as before. Nothing is blurred behind a
  panel any more, which is also work the app stops doing every time one opens.
  Glass stays the default, and is unchanged.

### Changed
- **The burger menu is a menu again.** What is left in the dropdown is what a
  dropdown is good at: the notebook actions — New, Open, Save, Save As, Export,
  Export Copy, Print — one press away, and the three doors out (*Settings…*,
  *Customize Shortcuts…*, *Guided tour…*). Every preference moved to the
  settings window; nothing was removed, and the paths in this changelog and the
  README still read the same way — *Settings ▸ Tools ▸ Experimental* is now a
  rail entry rather than a header you scrolled past.
- **A shortcut whose feature is switched off now looks switched off.** The
  shortcut editor was built once and kept, so it went on offering
  `Ctrl+Shift+A` as a live, rebindable key for a voice assistant that had been
  turned off since — the key did nothing, and the panel gave no hint of why.
  Such a row is now greyed out the moment the feature goes down, whether the
  panel is open at the time or not, and says which switch to flip. The binding
  itself is still shown, because it is what comes back when the feature does.

### Performance
- **Pointing at the page no longer redraws it.** The canvas keeps a rendered
  copy of the page and puts it back on screen a piece at a time, which is far
  cheaper than drawing the page again — but it stood that copy down for the
  whole of *any* gesture, including two that change nothing underneath them.
  The laser trail and the lasso outline are now drawn over the top of the page
  rather than being part of it, so a sweep of the pointer or a lasso round a
  paragraph costs what it looks like it should: on a page of four hundred
  strokes, the laser went from 750 ms of processor time per second of use to
  317, and lasso select from 732 to 233. The trail and the outline are drawn
  the same way to the pixel — both were compared against the old code frame by
  frame before this landed. Two things follow from where they moved: neither
  can end up in an export or a print any more, and a talk only stands the
  page copy down while the spotlight or a replay is actually animating, rather
  than for its whole length — which is what the laser needed, since that is the
  tool a talk opens with.

- **Writing no longer redraws the page under your hand either.** The pen was
  the last tool still repainting the whole page for every sample the stylus
  sent, which on a busy page is most of what drawing costs — the stroke's own
  size barely came into it. The page under a stroke is not changing while you
  write it, so it now stays a copy, and the growing ink is drawn over the top
  the same way the laser and the lasso are. On the same four-hundred-stroke
  page a second of drawing went from 152 ms of processor time to 61.

  The rule that mattered has not bent: ink still never lands *inside* a copy of
  the page. It is kept out of every copy that gets taken instead of forcing the
  page to be redrawn, which also means a half-finished translucent highlighter
  dab can never be composited into one twice. The ink itself is drawn to the
  same pixel as before — pen and highlighter, zoomed in and out, long strokes
  and single dabs were all compared frame by frame against the old code. Rest
  the pen to snap a shape and the countdown ring, which does animate over the
  page, hands the stroke back to the page for the rest of that gesture.

### Fixed
- **An inserted PDF prints as its pages again.** A page holding a column of PDF
  cards was only cut between them on a banded layout, so on the plain infinite
  canvas — most notes' format — the whole document was still squeezed onto one
  sheet. Cards nudged into each other by a drag had no gap to fold down the
  middle of and fell back to the note format's own bands, cutting through every
  card; each now gets a sheet that reaches far enough to hold it whole, so the
  seam prints on both rather than off the end of either. And a page too tall for
  one sheet, printed *Together* at actual size, came out as its middle with the
  rest nowhere: *Together* promises the whole page, so one that does not fit is
  shrunk to the paper while one that does is still printed 1:1.
- **Cut, Copy and Paste in a text box's right-click menu did nothing at all.**
  The menu called methods the box never had. They now run through the same
  equation-aware clipboard path as Ctrl+X/C/V.
- **Something selected now always deletes.** A stroke or box could get into a
  state where it was selected, with its handles showing, and Delete simply did
  nothing to it — no error, no removal, just a redrawn canvas and the item
  still sitting there. The page's list of content was searched one way and the
  things on screen were looked up another, so an item whose underlying record
  had been rebuilt beneath it — after a reload, or restoring an earlier
  version — matched neither and quietly produced no edit at all. Both now agree,
  and anything on the canvas with no record behind it, which could never have
  been saved anyway, is taken off rather than left there permanently
  undeletable.

## [0.10.2] — 2026-08-03

### Added
- **A file you just wrote says where it went, and takes you there.** Exporting a
  page, copying the notebook or saving a print as PDF used to end with the path
  pasted into the message, which left you to go and find the file by hand. The
  path is now a row of its own under the message: click it and the folder opens
  in the file manager. Long paths are shortened from the left, so the file's own
  name — the part you are looking for — is the part that survives.

### Changed
- **The window opens maximized.** It still remembers the size it was left at,
  because that is what restoring it back down lands on.

### Fixed
- **A very long word walked off the page.** A run of letters with nowhere to
  break it kept going sideways past the edge of its box instead of continuing on
  the next line, once the box had grown as wide as it is allowed to get. Such a
  word now breaks where it runs out of room.
- **Right-clicking selected text opened the wrong menu and lost the selection.**
  The menu over selected text was the platform's plain one rather than the app's,
  and the click moved the caret to where it landed — dropping the very text that
  Cut and Copy were there to act on. The selection now stays, and spelling
  suggestions still come from the word under the pointer.

## [0.10.1] — 2026-08-02

### Fixed
- **A selected text box wore two outlines.** The box drew one to show its
  bounds and the selection overlay drew another two pixels outside it, which
  reads as a doubled border rather than as one selection. The overlay's is the
  one that stays, since it is what a selected stroke or image wears too and it
  is what the handles attach to. The box's own outline is not gone: it still
  marks the edit region while you are typing, and it comes back if the overlay
  goes away with the box still selected — which is exactly what switching to
  the text tool leaves behind.

## [0.10.0] — 2026-08-02

### Added
- **Printing has a window of its own.** Ctrl+Alt+P used to hand off to
  `QPrintPreviewDialog` — a platform window dropped into the middle of a program
  that is otherwise one continuous material, offering the settings Qt happens to
  expose rather than the ones a page of notes needs. It is now a glass card over
  the window: the sheet on the left, the settings on the right, and every one of
  them redraws the preview through the layout the print itself will use, so what
  you see is the paper rather than an approximation of it. Printer, copies, page
  range, paper size, orientation, margins, two-sided, collation, greyscale,
  scale and whether the page's title comes along are all there; *Save as PDF*
  writes the file instead of sending it anywhere. The title choice is shared
  with the file exports, since the same row is either page content or it isn't,
  whichever door you left through.

- **A page prints as the sheets it is made of.** A page can be more than one
  piece of paper — sheets stacked with the `+` under a fixed page, or a layout
  that just keeps growing downward — and all of it used to be shrunk onto a
  single sheet, which for a three-deep stack meant three A4 pages at a third of
  their size. **Sheets → Separate** now gives each its own paper: a stack comes
  out as its sheets, each at its own true size, and an endless page is cut into
  bands the height of its own format, every band full height so all the sheets
  come out at one scale. **Together** keeps the old behaviour for when the whole
  page is the point. The preview's arrows walk through every sheet that will
  come out, naming which page and which sheet of it you are looking at, and the
  sheet count at the bottom is what the printer will actually consume.

- **The preview zooms.** A whole A4 sheet inside a dialog is about the size of a
  postcard, which is enough to check a margin and not enough to check anything
  else. `+`/`−`, the scroll wheel or a double-click magnify up to 5x and the
  sheet can be dragged around under the window. Magnifying re-renders the sheet
  at its new size rather than scaling the fitted image up, so it shows more
  detail rather than bigger pixels — capped so one preview cannot cost more than
  about 64 MB.

- **The printer list says when it is empty.** With no printers set up, the only
  entry was *Save as PDF*, which reads like the feature is missing rather than
  like the computer has no printers — it now says so in as many words. The list
  comes from CUPS and is asked for once per session, so *Look for printers
  again* at the bottom of it picks up a printer switched on since launch.

- **A text box grows to fit what you type.** Every new box was born 220px wide
  and wrapped there, so a four-word note came out as two lines in a box three
  times longer than it needed and a long one wrapped early for no reason. A box
  now starts small and widens with the text, up to 520px or the right edge of
  the page, whichever comes first; past that it wraps and grows downwards as
  before. Drag either side handle and it stops: a width you chose is yours, and
  the box goes back to tracking the text only if you undo that drag. Boxes
  already saved keep the width they were given.

### Changed
- **The print card is near-solid.** It was made of the same glass as the
  toolbars and the settings popup, which is right for something you look past
  and wrong for the one window whose entire job is a sheet of paper: the note
  page showing through it competed with the preview. The card is now almost
  opaque, the scrim behind it darker, and it takes as much of the window as it
  can without stopping being a card — on a 1500px window the preview is roughly
  twice the area it was.

- **The settings popup is nine sections instead of nineteen.** It had grown one
  header per control — *Theme*, *Accent Colour* and *Sidebar Side* were three
  titles for "how the app looks", *Rendering* and *Canvas Rendering* were two
  adjacent titles for one topic, and *Equations* and *Keyboard* were a title
  each for a single switch. Reading it meant scrolling past more headings than
  settings. Everything that answers the same question now shares a section and
  wears a caption instead: **Notebook**, **Saving**, **Appearance**, **Page**,
  **Pen & Stylus**, **Canvas**, **Behaviour**, **Tools**, **Help**. Nothing was
  taken away except *Quick Zoom*, whose three buttons were the `Ctrl` `+` /
  `−` / `0` shortcuts wearing a second face. The rule from here on: a new
  setting joins a section, it does not bring its own header.

- **Autosave moved in with version history.** They answer the same question —
  when does the work reach the disk — and both are ranges rather than modes, so
  the row of interval chips became another slider in the panel behind
  **Saving → Autosave & History…**, next to snapshot interval and retention.
  They used to sit under separate headers a scroll apart, which invited setting
  one and forgetting the other.

- **Page layout is a dropdown.** Eight chips wrapped over three rows of a grid,
  and the wrap split the scrolling family (*Infinite*, *Semi-Infinite*, *A4
  Infinite*, *A5 Infinite*) across them. One line saying **Paper: A4 ▾** reads
  faster, and matches the background picker it sits next to in the toolbar.

### Fixed
- **A text box no longer flickers or crawls while you resize it.** Setting the
  width wrote the box back to its model, and part of that write is the rule that
  keeps items on the page — so every frame of a resize near an edge shoved the
  box a little further from under the pointer (74px over seven frames, measured)
  while re-rendering its cached pixmap from scratch, glyph by glyph. Resizing
  and rotating now ride the drag the way ink already did: no cache, no model
  write, and one page-fitting pass on release. The width also tracks the pointer
  one pixel for one, and the edge you are not dragging holds still.

- **A text box offers the two handles that do something.** It had all eight, and
  six of them could not resize it — a box is as tall as its text needs, so
  dragging the top edge slid the whole box upwards and dragging a corner moved
  it diagonally while changing the width. Only the left and right handles remain,
  and they sit clear of the text instead of on top of the first and last
  character. Strokes and images are unchanged.

- **Tab indents instead of typing a tab.** Inside a bullet, Tab dropped a literal
  tab character into the line: the text slid right, so it looked like the item
  had been nested, but the bullet itself never moved and the list had no idea
  anything had happened — an indent that survived nothing, not even reopening
  the page. Tab now nests the item and Shift+Tab lifts it back out, rejoining
  the list it came from rather than starting a new one beside it. Each level
  takes its own marker (● ○ ■, and 1. a. i. for numbered lists) so the depth is
  readable without counting pixels. On a line that is not a list, Tab moves the
  block's indent; in a table, it walks to the next cell and past the last one
  adds a row. The indent/outdent operations existed in the code all along and
  had simply never been wired to a key.

- **Backspace at the front of a list item steps out one level.** It used to drop
  the item out of the list from however deep it was nested, and Qt folds the
  list's indent into the line on the way out — leaving a plain paragraph
  stranded at an indent with no bullet to explain it and nothing in the UI to
  clear it. It now outdents a level at a time, and the line that finally leaves
  the list leaves it flush.

- **`- ` and `# ` work in front of text that is already there.** Both triggers
  compared the whole line against the prefix, so they only ever fired on an
  empty one. Putting the caret at the start of a written line and typing `- `
  left the characters sitting there literally. They now read what has been typed
  up to the caret, and a heading restyles the words already on the line rather
  than just the ones typed after it. `- ` in the middle of a line is still
  ignored.

- **A bullet on an indented line does not indent twice.** Indenting a line and
  then bulleting it added the list's own indent on top of the block's, putting
  the item a level further out than the text it replaced. The block hands its
  indent to the list instead.

- **Two quick Tabs only makes a table on a blank line.** The Tab-Tab shortcut for
  a 2-column table fired anywhere outside a table, so Tab-Tab meaning "nest two
  levels" produced a table in the middle of a list. It is now limited to blank
  lines that are not list items, and the indent the first Tab applied is rolled
  back rather than left under the table.

- **Two fingers keep panning even once they have pinched.** Panning and
  zooming were treated as modes: the first frame in which the gap between the
  fingers changed by 8 px — which a hand simply resting two fingers on the glass
  produces by accident — latched the gesture into zoom-only until every finger
  came off. The canvas would stop following the hand mid-drag and start zooming
  in and out instead. They now run together, which is what the fingers were
  asking for: the view goes where they go, and the pinch, when there is one,
  rides on top of it.

- **A pan no longer zooms a little on the way.** With pan and pinch running
  together, the zoom was still being read one frame at a time — and two
  fingertips never hold a fixed separation, because the digitiser wanders and a
  travelling hand splays. That noise went straight into the scale as a random
  walk: a plain two-finger drag measured 0.96x by the end of it, in a direction
  that changed from gesture to gesture. Separation is now smoothed and held
  against a reference that creeps along with slow drift, so only a deliberate
  break away from it counts as a pinch, and changes below the noise floor are
  banked rather than applied. The same change fixes the opposite complaint:
  because a pinch is measured against that reference instead of the previous
  frame, a *slow* spread now zooms — before, fingers could travel from 100 px
  apart to 180 px without the canvas changing size at all, since no single frame
  moved the required 8 px. Crossing into a pinch costs no scale of its own, so
  it opens where the fingers are rather than jumping.

- **A slow two-finger drag moves the canvas.** Travel under the 2.5 px deadzone
  was discarded outright, so a deliberate, careful pan moved the fingers and not
  the page. It now accumulates until it is worth spending.

- **The eraser navigates by touch like the pen does.** A finger panned and two
  pinched under the pen and the highlighter, and did neither under the eraser —
  which had nothing to do with the eraser and everything to do with it not being
  a *subclass* of the pen. Touch events fell straight through to Qt's pinch
  recogniser, which can zoom and cannot pan, so switching to the eraser quietly
  cost you panning until you switched back.

- **Palm rejection no longer leaves two things steering the canvas.** The
  stylus coming near mid-gesture drops the touch state, and the flag that keeps
  Qt's own pinch recogniser off those fingers was only ever set when they first
  landed — so it stayed off for the rest of the gesture and the recogniser
  zoomed alongside the pan.

- **Escape puts a selection down.** It cleared the selection on the items and
  left the outline and handles on screen, which is the half the user can see.

- **The hold-to-snap countdown is visible in a dark theme.** The ring at the pen
  tip was drawn in the *stored* pen colour, and default ink is stored black and
  comes out white under a dark theme — so the countdown was being drawn in black
  on a dark canvas. It now resolves the same way the ink and the pen cursor do.

- **Hiding the page title no longer shifts the print down a title's worth.**
  Content on a page that grows downward is inserted below the title band, so on
  a page cut into sheets that band's height is empty space at the top of the
  first one — and empty space at the top pushes the bottom of every sheet onto
  the next sheet's paper. Four pages of notes came out as five, each cut across
  the fold, and turning the title off did nothing about it because the space was
  in the layout rather than in the title. Dropping the title now drops the space
  it occupied: the sheets start at the first thing actually on the page.

- **An inserted PDF prints as the PDF.** Its pages arrive as a column of linked
  cards, and cards are already pages of paper — but the fold was still being
  taken at the note format's own height, which is not theirs, so a four-page PDF
  came back as three or five sheets of halves. A page holding one inserted PDF
  is now cut *between* its cards, down the middle of each gap, so every card
  gets a sheet to itself. The cuts still tile the whole page, so a note written
  beside or between the cards goes with the card it is nearest rather than being
  dropped.

- **Ink a few pixels past the last fold no longer earns a near-blank sheet.**
  The 2% of slack that already kept a single-sheet page from becoming two now
  applies at every fold, not just the first.

### Performance
A measured pass over the paths that run while you are drawing, saving or
searching. Everything here was verified to produce identical output — the
background and laser-trail rewrites were compared against the old code
pixel-by-pixel, the ink smoothing element-by-element, and the save gating with a
real write-and-reload round trip — so none of it should be visible except as
time not spent.

- **An idle app stops rewriting the page it is showing.** Autosave serialised
  and wrote the open page on every tick whether or not anything had changed:
  31 ms on a 200-stroke page, 452 ms on a 3000-stroke one, on the UI thread,
  including while the pen was down. It now writes only when the page is dirty
  **or** its state token has moved — a fingerprint of the fields that are
  assigned straight onto the model with no signal behind them (title, layout,
  background, ruler, sheets, tags, links, presentation frames). An idle tick
  costs 1.5 µs and touches no file. The workspace checkpoint is gated the same
  way, against a token that mirrors what it writes field for field.

- **Saving no longer walks every section folder.** Mapping a section to its
  directory opened and parsed every `section.json` on disk, once per page save
  *and* once per section in the checkpoint — one tick was roughly S² file reads.
  A uid→folder hint is kept and re-checked against the file before it is
  trusted, so a folder renamed or deleted behind it falls back to the scan:
  32.4 ms → 1.5 ms per tick at 50 sections.

- **Media is not re-hashed on every save.** A page's assets were SHA-256'd from
  memory each time the page was written; a 40 MB PDF cost 43 ms a save for a
  digest that was already known. 0.011 ms now.

- **Deleting a large selection is instant.** Finding each selected item's model
  entry was a linear scan of the page's list, per item — deleting 300 items on a
  5000-stroke page was 1.5 M identity comparisons. One index built up front:
  21 ms → 0.8 ms.

- **Search stops re-parsing every text box.** Whole-notebook search re-derived
  the plain text of every box of every page on every settled keystroke; each box
  is four regex passes and an unescape. Memoised against the html it came from,
  so an edit anywhere still invalidates it: 15.5 ms → 0.7 ms per keystroke on a
  200-page notebook.

- **Drawing.** The stroke smoother runs off prefix sums rather than re-adding
  each overlapping window (2.5–2.75×, centreline bit-identical); a dashed or
  dotted stroke caches the outline used for hit-testing instead of re-building
  the stroker on every query (129×–2105×); the page's sheet geometry, which the
  ink path asks for twice per pen sample, is memoised on the three things it
  depends on (4.3× at one sheet, 25× at thirty).

- **Painting.** Offscreen sheets are skipped entirely when the background is
  drawn, the A4/A5-infinite backgrounds fill only their two gutters, theme
  colours are parsed once instead of per paint, a loading PDF's placeholder is
  built once instead of every frame (0.24 ms a paint), and the laser trail
  builds its segments and fades once per pass rather than per segment (1.32×,
  pixel-identical).

- **Launch and input.** Preferences share one lazily-built settings store rather
  than constructing one per read (67 reads on the launch path: 1.18 ms →
  0.05 ms), presentation frames resolve their annotations through one index
  instead of a scene scan each, and the cursor-debug log lines no longer build
  their f-strings when debugging is off (~1.6 µs per tablet event, at ~200 Hz).

## [0.9.0] — 2026-07-30

### Added
- **The graph plotter traces curves.** Hovering the plot now puts a point on the
  curve under the cursor and reads out its coordinates — in a bubble at the
  point itself and on the status line, together with the slope there. For
  `y = f(x)` the point slides *along* the curve at the cursor's x rather than
  hopping between samples, so reading a value off the graph is a matter of
  pointing at it. The overlay is blitted against a cached background instead of
  redrawing the figure, so it tracks the mouse without re-rendering the curves.

- **Points of interest are marked and snap the tracer.** Local maxima and
  minima, roots, y-intercepts and the intersections between curves are drawn as
  hollow rings, and the tracer snaps to one when it rides near it, naming what
  it found. Roots are bisected against the real function rather than read off
  the sample grid, so they are exact to the last digit shown; a pole is not
  mistaken for a root. Replaces the old extrema-only markers.

- **Keyboard navigation.** With the plot focused: arrows pan (Shift for a bigger
  step), `+`/`−` zoom, `F` fits the curves in view and `0` resets the window.

### Changed
- **The notebook sidebar starts collapsed.** It is a navigation aid rather than
  the workspace, so the canvas gets the room until you ask for it; click the
  strip at the edge of the window to bring it in, and it remembers what you
  chose. The guided tour reveals it for the steps that explain it.

- **Panning and zooming the plot no longer redraws the figure.** A matplotlib
  render costs 80 ms here — the grid, the ticks and the layout solver all redo
  themselves — so driving one per input event meant the view kept moving after
  you stopped. A gesture now blits the last rendered frame with the pan or zoom
  baked into a transform, the same frozen-frame trick the note canvas uses, and
  only renders for real when the blit can no longer honestly cover the window.
  A one-second trackpad pan went from 12.9 seconds of work to 0.3, and a pinch
  from 93 ms per step to 1.7. Also:

  - Constrained layout is re-solved only when the tick labels change width,
    rather than on every draw — half the cost of the draws that remain.
  - The scan for turning points is vectorised, which was the largest single
    cost of a pan settling (14 ms → 1 ms with three curves plotted).
  - Curves are sampled well past the window edges (1.25 view-widths each side,
    up from 0.5), since the draw costs the same whether it is handed 600 points
    or 6000 and it is what a pan reveals.

- **Navigation is no longer restricted.** The 2D plot now owns an explicit
  viewport that pan and zoom move freely in both axes, and it speaks the same
  input vocabulary as the note canvas: drag or two-finger scroll to pan, pinch
  or Ctrl+scroll to zoom, scroll-wheel to zoom about the cursor. Previously a
  trackpad could only zoom, and the default scale mode panned x alone.

  Curves are also sampled well past each edge, so panning and zooming out
  reveal real curve instead of a stump waiting for the resample.

- **The three scale modes are two controls.** `1:1`/`Auto`/`Manual` became a
  **Square** toggle (equal units on both axes — on by default for polar and
  parametric, where the shape is the answer) and a **Fit** button that frames
  the plotted data. The window still auto-frames a new function until you
  navigate, and then leaves the view alone. Square mode is now exact rather than
  approximate: the aspect is re-derived once the axes box has settled, since
  constrained layout only knows the real plot rectangle at draw time.

- **The plotter panel was rebuilt in the app's own material.** Segmented
  controls wear the sliding selection lozenge the toolbar and settings use,
  sliders are the glass lens sliders, and navigation buttons sit in a floating
  glass island over the plot. The rail is down to four sections — Functions,
  View, Display and a docked action bar — with the rest behind collapsible
  headers, and the info bar and hint line merged into one status line that
  carries the trace read-out while you hover and the navigation hint otherwise.
  Function rows lead with a colour dot rather than a swatch button.

- Minor gridlines under the major ones, so the plot reads as graph paper.

## [0.8.2] — 2026-07-29

### Fixed
- **Printing killed the app.** Ctrl+Alt+P died with a bare `Killed` and no
  traceback — the kernel's out-of-memory killer, not a crash in the print code.
  Strokes and text carry a device-coordinate cache, which is what makes panning
  and zooming cheap: the item is kept as a pixmap rendered at the size it
  occupies on screen. Sent to a printer, that pixmap is instead sized for the
  *printer's* device scale, and a print preview asks for 1200 dpi — roughly
  12.5x the canvas — so every stroke on the page requested a pixmap 156 times
  the area of the one it uses on screen. That came to 240 MB per page: a
  five-page preview held 1.2 GB, and the shortcut, which previewed the entire
  notebook, needed about 17 GB before it had drawn anything. Exports now switch
  the cache off before rendering, which is also the only correct setting for
  them — a cached item hands the output device a bitmap rather than the shapes
  it drew. The five-page preview is now 156 MB, and a 71-page notebook peaks at
  2.2 GB where it previously could not finish.

- **SVG exports were a picture of the page, not a drawing of it.** Same cause:
  ink came out as a single embedded raster with no vector paths in the file at
  all, so an exported note pixelated as soon as it was scaled. Strokes are now
  written as paths.

- **Each print leaked its preview.** The preview window is owned by the main
  window, so it — and every page it had rendered — stayed in memory after it
  closed, and printing repeatedly accumulated them for the rest of the session.
  It is now released when it closes.

- **The pen cursor lied about the colour it would draw in.** Ink stored as pure
  black or white is the *default* pen colour and follows the theme, so a stroke
  drawn in dark mode comes out white whatever the pen says. The cursor was built
  from the pen's raw colour and so kept showing a black dot leading white ink —
  after switching to dark mode, and permanently for anyone who picked Black from
  the colour list rather than leaving it on Automatic. Both now resolve the same
  way, and the cursor is rebuilt when the theme changes.

- **The tool cursor could go missing, or stop changing entirely.** Two separate
  causes. The canvas shows its cursor application-wide (the stylus doesn't move
  the X pointer, so setting it on the widget never shows), and it tracked
  whether one was up with a flag of its own. Anything else that popped Qt's
  cursor stack left that flag lying, and from then on every update edited an
  entry that was no longer there — a silent no-op, so the cursor stayed on
  whatever it happened to be. It now re-reads Qt's actual state and recovers.
  Separately, returning to the canvas re-armed the cursor but nothing pushed it
  back until the pointer next *moved*, which for a stylus hovering still is
  never — so the tool cursor could simply be absent after a toolbar click or a
  menu. Re-entering the canvas now restores it.

- **Panels kept the old theme's glass after a switch.** The settings popup and
  the find/history/trash panels are frosted glass over a snapshot of what's
  behind them, and they took that snapshot before the window and canvas had
  restyled — so a dark-mode settings card sat on a blurred light-mode window,
  showing through as a pale grey wash with a bright rim. The snapshot now waits
  for the restyle to reach the pixels, and open panels get a fresh one.

### Changed
- **Snapped rectangles keep the angle they were drawn at.** Hold-to-snap read a
  box off its axis-aligned bounding rectangle, so a rectangle drawn on a tilt
  stood bolt upright the moment it snapped — and a diamond came back an upright
  square of twice the area, which is exactly what a bounding box around one is.
  Ellipses and triangles had always kept their orientation; rectangles now do
  too, fitted to the tightest box around the ink rather than the upright one. A
  box drawn within 7° of straight is still pulled square to the canvas: at that
  scale the tilt is hand wobble rather than an angle anyone meant. Holding and
  turning a tilted box still latches it onto a quarter turn — the latch counts
  from the angle the box was drawn at, so "on an axis" means the canvas's axes
  and not the box's own.

- **Ctrl+Alt+P asks what to print.** It went straight to a preview of the whole
  notebook, which is rarely what you want from a keyboard shortcut and, on a
  notebook of any size, is the expensive thing to do by accident. It now offers
  the current page, its section, or the whole notebook, with the page count on
  each so the size of the job is visible before you commit to it; the question
  is skipped when there is nothing to choose between. *Settings → Print…* asks
  the same. The sidebar's *Print Page…* and *Print Section…* are unchanged, and
  still go straight to the preview.

## [0.8.1] — 2026-07-28

### Added
- **Print, and export as PNG or SVG.** Export offered exactly one format, and
  there was no way to reach a printer at all. **Ctrl+Alt+P** — or *Settings →
  Print…*, or *Print Page/Section…* in the sidebar's right-click menu — opens a
  print preview, which matters here because paper almost never matches a note
  page's proportions: each page is scaled to fit the paper and centred, and the
  preview is where you see that before spending ink. Export's save dialog now
  carries a format list rather than a fixed `.pdf`, so the same flow writes PDF,
  PNG (at 2x for crisp ink) or SVG; picking the format and picking the name are
  one step. Neither image format has pages, so exporting several writes
  numbered files beside the name you chose.

- **Emoji render.** Typing one used to leave a blank gap: Qt can only draw
  colour emoji from bitmap or outline fonts, and current distributions ship
  Noto Color Emoji in the COLRv1 format only — which Qt measures, lays out, and
  then paints as nothing. The app now carries its own copy (Noto Color Emoji's
  bitmap build, renamed so it can be named unambiguously next to the system
  one) and names it behind every font it uses, so emoji appear in notes, page
  titles, tags, the sidebar, search results and the panels. Text without emoji
  measures exactly as it did before.

### Changed
- **Selection handles hold their size as you zoom.** They were drawn in canvas
  units, so the corner grips and the rotation handle were specks at 40% and
  slabs covering the ink at 400% — and the ruler's grab dots drifted away from
  the grab radius, which was always measured in screen pixels. Handles, the
  delete button, the ruler dots and the rotation dial are now sized in screen
  pixels at every zoom level, and the dial's protractor stays legible instead
  of scaling off the edge of the window.

- **Version history has its own panel.** Its four settings were four rows of
  chips in the settings popup — a wall of numbers in a menu that is meant to be
  skimmed. **Settings → Version History → History & Backups…** now opens a
  glass card of its own with the snapshot interval, how long versions and
  deleted pages are kept, and the disk budget as sliders, since all four are
  ranges rather than modes. A slider commits when you let go of it, not on
  every step you drag past, so sweeping retention down to 1 day and back no
  longer prunes the store on the way.

### Fixed
- **Shapes got thinner the moment they snapped.** Hold-to-snap replaced your
  ink with a clean shape drawn at `base_width × average pressure`, but freehand
  ink is never painted thinner than 75% of its base width no matter how light
  the pressure. A line held at a normal stylus pressure of 0.35–0.5 therefore
  came back 1.75–2.4x thinner than the stroke it replaced, which reads as the
  shape having shrunk. Snapped shapes now use the same width curve as the ink
  they replace, so only the geometry changes. (The geometry itself was already
  faithful — measured at 1.000x for rectangles and lines and 0.999x for
  ellipses.)
- **PDF pages that stayed on "Loading PDF…".** A card asks for its pixels the
  first time it is painted, but skipped the request on scenes being rendered
  offscreen for an export. The pan render buffer, added in 0.8.0, is flagged
  the same way — and it paints the first frame a card is ever visible in, so
  the one paint that was supposed to place the order never did. The card's
  cached frame then held that placeholder, and only a redraw the buffer could
  not serve — starting a stroke, dragging something — would finally load it.
  Export scenes are now marked as such explicitly, and a card on the canvas
  loads as soon as it is on screen.
- **Panning and zooming a page with PDFs on it.** Each card kept a
  device-resolution copy of itself to make panning cheap, which the render
  buffer has done for the whole viewport since 0.8.0 — leaving the copy to
  claim up to 138 MB across six cards (evicting the stroke caches that do earn
  their keep) and to be rebuilt from scratch every time the zoom settled.
  Beyond about 1.4x zoom Qt gave up caching a card whole and rebuilt part of it
  every single frame. Dropping the per-card copy holds a redraw flat at ~5 ms
  from 1x to 3x zoom, where it used to climb from 5.8 ms to 10.5 ms, and caps
  the worst pan frame at 3.2 ms instead of 10.2 ms.

## [0.8.0] — 2026-07-27

### Added
- **Deleting a page or a section is no longer permanent.** Both used to remove
  the files there and then, and undo did not survive a restart — one misclick
  and a term of notes was gone. Deletions now move into a `.trash/` folder
  inside the notebook, reachable from **Recently Deleted** at the bottom of the
  sidebar, which stays hidden until there is something in it. Restoring a page
  puts it back in its original section *at its original position*, or in a
  section named after where it came from if that one was deleted too; restoring
  a section brings back every page in order. Entries older than 30 days are
  cleared when the notebook opens, and anything can be deleted for good from
  the panel.

- **Every page keeps a history you can go back through.** Deleting was the
  loud way to lose work; quietly editing a page and letting autosave write over
  it was the other, and undo has never survived a restart. The notebook now
  stores snapshots of itself — when it opens, at most every 15 minutes while
  you are actually working, before a bulk delete or an import, and on quit —
  and right-clicking a page offers **Page History…**, a list of its stored
  versions with a thumbnail of each. Restoring one puts that version back on
  the page; the current state is snapshotted first, so a restore you did not
  mean is itself undoable. Versions are kept for a week by default and are
  cheap: pages are stored compressed and shared between snapshots, so a page
  you have not touched costs nothing to keep and a day's editing runs to a few
  hundred kilobytes. **Settings → Version History** carries the interval, how
  long to keep versions, a disk budget with a live reading of what history is
  actually using, and a switch to store it outside the notebook folder so it
  never syncs with it.
- **Export Copy** in the settings zips the entire notebook — pages, assets and
  trash — into a single file you can put on another disk. Version history
  answers "I broke this page"; this answers "I lost the machine".

### Fixed
- **Panning is fast on a display at 125%, 150% or 175% scaling.** The buffer
  that makes a pan cost one copy instead of a full redraw only worked at 100%
  and 200%, and switched itself off at everything in between — which is what
  most laptops actually run. It works at any scaling now: a pan measures 0.33 ms
  a frame at 125% where it used to take 3.4 ms, and the frame it produces is
  identical, pixel for pixel, to one drawn from scratch. The reason it was
  limited is that a rasterized buffer can only be moved by whole screen pixels,
  and at 125% scrolling by one pixel moves the page by one and a quarter; the
  quarter is now accounted for rather than avoided.
- **The page background is sharp on a scaled display.** Grid, dots, squares and
  ruling are drawn by repeating one pre-rendered patch of the pattern, and that
  patch was being rendered at the size the window *reports* rather than the
  size it is actually shown at — so on any display above 100% the system
  stretched it, and the lines came out soft and slightly uneven. Noticeable at
  200%, worse at 125% where the stretch does not divide evenly. Drawing the
  background also got about twice as fast at fractional scaling as a result.
- **Nothing stored inside the notebook folder can masquerade as your notes.**
  Loading a workspace read *every* directory in it looking for pages and kept
  whichever copy was newest, so a stored page could quietly replace the live one
  or bring a deleted page back as a "Recovered" section. Folders beginning with
  a dot are now skipped — the trash above depends on it.
- **A formula copied out of the equation editor pastes as a formula.** Copying
  from inside an equation puts its LaTeX on the clipboard too, so the same
  `Ctrl+C` is worth something in another app — but pasting back into ordinary
  text took that plain text, and a copied matrix landed as
  `\begin{bmatrix} & \\ & \end{bmatrix}` in the middle of a sentence. Such a
  paste now rebuilds the rendered equation, in the same text box or any other.
- The README described autosaves as going to
  `~/.local/share/penultimate/autosave/`. They have never gone there; the
  constant naming that folder was dead code and has been removed, and the README
  now describes the atomic write into the workspace that actually happens.

## [0.7.0] — 2026-07-26

### Added
- **The ruler moves under a pen or a finger.** Its two handles only ever
  answered the mouse — with a stylus in hand the ruler could be turned on but
  not placed, which is most of what a ruler is for. Pen and touch now grab them
  too, with a target sized to the device rather than to a mouse hotspot.
- **Graph View and Presentation open from the settings panel.** Both were
  keyboard-only (`Ctrl+G`, `Ctrl+Shift+P`), so unless you had read the tour you
  had no way of knowing they existed. They sit beside the plotter now.

### Fixed
- **Resizing or rotating a selection no longer deforms the ink.** Keeping a
  selection on the page clamped every stroke *point* to the page edge
  individually: a shape grown past the margin silently stopped growing, and a
  rotated one came back kinked, with points piled up tightly enough that the
  curve through them zigzagged. Ink can only move rigidly, so the whole
  selection is now offered one shift instead — and something too big to fit is
  left overflowing rather than crushed.
- **The same, for the drag after a hold-to-snap.** Resizing a freshly snapped
  shape before lifting the pen ran through the same clamp, which turned an
  oversized square into an arbitrary quadrilateral and a circle into the page
  border itself.
- **Rotating and scaling a selection is smooth.** Both dragged the whole
  stroke's geometry through a per-frame rebuild while the device cache re-rendered
  it — off-screen parts included — at every step: 21 ms a frame for an 800-point
  stroke, 87 ms at 2000. A scale now rides the item's own transform where a
  rotate already did, and the cache steps aside for the drag. Measured 21 → 8.4 ms.
- **Large or rotated strokes no longer tear into fragments.** The guard that
  keeps a stroke's cached pixmap inside what the driver will allocate measured
  the shape before its rotation and ignored the screen's pixel ratio, so on a
  HiDPI display a rotated stroke crossed the real limit at half the size the
  guard was watching for.
- **The OS cursor stops flashing through the pen one.** Hovering re-pushed the
  application cursor on every tablet event — hundreds a second — and each push
  left the stack empty for the instant in between. The eraser also rebuilt its
  cursor pixmap from scratch on every one of those events.

## [0.6.0] — 2026-07-25

### Added
- **Copy and paste part of an equation.** Editing a formula, you could copy the
  whole thing as a block or nothing at all — rebuilding a subscript you already
  had two lines up meant typing it again. Select a run inside a formula with
  `Shift`+arrows, by dragging across it, or with `Ctrl+A` (press it again to
  take in the enclosing fraction/root/script), then cut, copy and paste it: back
  into the same formula, into a different one, or over a selection to replace
  it. Double-clicking selects the box you land in.

  A selection is always a run of side-by-side terms in one box — "half a
  numerator and half a denominator" isn't a thing a formula can hold — so
  reaching across a construct takes the whole construct, and pressing `/` or `^`
  with something selected makes it the numerator or the base.

  A copy also leaves plain latex on the clipboard, so the same `Ctrl+C` is worth
  something in a LaTeX document or a terminal, and latex copied from elsewhere
  parses on the way in.
- **`penultimate update`.** Updating used to mean remembering to pull, and then
  remembering that the dependencies might have moved. The command fetches,
  fast-forwards and reinstalls in one go, shows you the commits it is about to
  take, and refuses to touch a checkout with uncommitted changes.
  `penultimate update --check` reports without changing anything, and
  `penultimate version` says what you are running.
- **The highlighter has its own colour.** Picking a colour for the highlighter
  no longer repaints the pen you were just writing with — each keeps its own,
  alongside the widths they already kept separately. "Automatic" ink stays a
  pen idea rather than offering a black highlighter, and the highlighter has no
  dash-style menu: a dashed highlighter reads as a mistake, not a mark-up.
- **Double-clicking a text box switches to the text tool.** Doing it with the
  select tool already dropped a caret in the box, but the toolbar kept claiming
  "select" while you typed. It now says what the canvas is actually doing.

### Changed
- **The accent colours are swatches, not names.** "Clay", "Sage", "Indigo" set
  an expectation each hue then had to live up to, and took two rows of chips to
  say it. Settings › Accent Colour now shows the colours themselves in one row —
  the selected one wears a ring, the last swatch opens the picker and previews
  whatever custom colour is live. The names are still there as tooltips.

### Fixed
- **The axis marks around a snapped shape line up with it.** The four ticks
  that say a held shape has come onto a canvas axis were hung on the shape's
  rotation pivot — the average of the points you drew, which for anything
  hand-drawn sits wherever the samples happened to bunch up. On a rectangle
  that put them a tenth of its width off-centre, so the thing meant to confirm
  the shape was square looked crooked. They now sit on the shape's own box, an
  equal margin off every edge.
- **The equation `\command` suggestions follow the canvas.** The popup is a
  floating window pinned to a spot on the page, and panning or zooming used to
  leave it parked where the page no longer was.
- **The window can be resized again.** A single row of toolbar controls is
  naturally wider than a 1366-px laptop screen, and Qt turns that into a hard
  minimum for the whole window — so it opened partly off-screen, could not be
  tiled or shrunk, and on Wayland fought the compositor for its size (which
  showed up as pan and zoom "rebounding"). The bar now collapses as it narrows:
  the width readout and zoom percentage go first, then the ruler, insert,
  undo/redo, spell-check and background controls move into a `⋯` menu, so the
  window closes down to about 900 px with nothing unreachable.
- **The window reopens where you left it**, at a size that fits the screen it
  opens on, instead of always at a fixed 1280×800.
- **The app icon shows up on Arch and other distro-packaged setups.** The icon
  was an SVG, which Qt can only draw with its svg plugin — a separate package
  on some distros, and without it the window got the toolkit's blank default.
  It is a PNG now, it is the actual brand icon rather than the placeholder it
  had been since the rebrand, and the installer registers it in the icon theme
  with a `StartupWMClass` so taskbars match the window to it.
- **Losing a text box with a formula open no longer takes the app with it.**
  The caret in an equation blinks on a clock of its own, and that clock kept
  running after the box it was drawn in had gone — the next tick repainted
  something that no longer existed, which Qt answers by closing the app on the
  spot. Switching page, undoing the box away, or quitting mid-equation could
  all do it.
- **A text box is no longer selected and editable at the same time.**
  Double-clicking one with the select tool drops the caret in, as before; a
  click after that used to raise the selection handles while leaving the box
  typeable. Clicking inside now moves the caret (and double-clicking selects a
  word, or re-opens an equation), while clicking away commits the edit and goes
  back to selecting.

## [0.5.0] — 2026-07-22

### Added
- **A connections row under every page title.** Tags and links now live in a
  row of chips below the title, with a `+` that is there even when the row is
  empty — linking two pages no longer means finding somewhere to put a text box
  and typing `[[Brackets]]` into it. The `+` opens a search over every page,
  section and tag in the notebook; type something new to coin a tag. Click a
  chip to follow it, or its `×` to take it off. Links made here are stored by
  id, so renaming a page does not break them, and they show up in the graph
  view alongside the inline ones. Typing `[[links]]` and `#tags` into your notes
  still works exactly as before.
- **Pick the app's accent colour.** Settings offers clay (the original), sage,
  indigo, plum, amber and slate, plus a colour picker for anything else. The
  choice carries through everything that was coral: the active tool, the
  selected page, chips, the width slider, selection outlines and link chips.
  Whatever you pick, its tinted backgrounds and text shades are derived from it,
  so the whole set stays in balance in both light and dark.
- **The sidebar can sit on the right.** Settings › Sidebar Side. The hover strip
  that collapses it moves with it and points the right way.

### Fixed
- **Zooming the graph view no longer drifts sideways.** A wheel gesture eases
  over many small steps, and each one re-measured the point under the cursor
  from an already-rounded scroll position, so the error compounded — ten notches
  slid the graph roughly 260 px off the point being zoomed into. The anchor is
  now fixed once at the start of the gesture and the scroll offsets are rounded
  rather than truncated; the same ten notches now drift under a pixel.
- Quitting with the settings panel still open could crash on the way out.
- **Copy and paste now carries inline equations.** An equation's model lives in
  a per-text-box registry, not in the document, so a plain rich-text copy pasted
  an empty glyph — nothing at all in a different text box. Copy, cut and paste
  now ride the models alongside the text and re-key them on paste, so a pasted
  equation is a fully independent copy (editing it no longer changes the
  original) and survives crossing between text boxes.
- **A way back to theme-adaptive pen ink.** Picking any pen colour turned off
  the ink that follows the light/dark theme, with no way to switch it back on;
  the colour menu now has an **Automatic** entry that restores it (black on
  light, white on dark).

## [0.4.0] — 2026-07-22

### Added
- **Rotation snaps to the canvas.** Rest the rotate handle within a few degrees
  of a quarter turn for half a second and it latches there exactly — 90° is now
  reachable, not just approachable. A protractor around the pivot shows where
  the turn started, where it is, and which axis it is about to take; Shift
  turns in 15° steps instead. The same latch applies while you hold and turn a
  freshly snapped shape.
- **Rotations are remembered.** Turn something upright and it still reads 90°
  the next time you grab it, rather than starting over at 0°.
- **Canvas tick marks while turning a snapped shape**, fading in as it comes
  level or upright and going solid the moment it latches — the difference
  between nearly and exactly, which the eye cannot see on its own. They sit
  clear of the shape rather than crossing it, so nothing is drawn over your ink.

### Fixed
- **Stray dashed selection outlines could be left behind on the canvas.** A
  press whose release never arrived — palm rejection, a stylus button, a tool
  switch mid-drag — started a second lasso and orphaned the first, with nothing
  left owning it to take it back out. Removing any of the transient overlays
  now also repaints the area they occupied, so their pixels cannot survive in
  the viewport buffer either.
- **Hold-to-snap now works with a stylus.** A pen is never perfectly still, and
  every tremor sample both restarted the countdown and piled onto the end of
  the stroke, so the hold often never completed — and when it did, the shape
  was being read with a knot tied in its tail. The countdown now survives small
  movements, the resting samples are trimmed before recognition, and a ring at
  the nib shows how long is left. A hold that finds nothing keeps looking
  instead of going quiet.

### Changed
- **The add-sheet button on fixed page formats now always adds a sheet.**
  Picking a format other than the current one used to create a whole new page
  in the section; it now stacks another sheet onto the page you are on, at that
  format's real size — an A5 sheet under an A4 one is genuinely smaller, and
  narrower sheets sit centred in the stack. Its menu is glass now, too, instead
  of a stock Qt dropdown.

## [0.3.0] — 2026-07-21

### Added
- **Guided tour.** A four-step core chapter runs on first launch (canvas,
  toolbar, sidebar, ruler and undo), with four opt-in chapters — Writing, Pen
  tricks, PDFs & media, and customisation — replayable from Settings. Any step
  or the whole tour can be skipped.
- **Contextual tips.** Single, dismissible nudges toward features that are easy
  to miss. Some wait until they become relevant (notebook search once you have
  a handful of pages, the graph view once pages link to each other, spell check
  once you write at length); the rest surface over the first few sessions.
  One per launch, never during the first, and never while you are typing.
  "Don't show tips" silences all of them.
- **Settings now persist across launches.** Autosave interval, theme, pen and
  highlighter widths, pen colour, pen and selection styles, eraser size, stroke
  recognition, stabilisation, pressure smoothing, palm rejection, text size and
  the rendering options are all remembered. Previously only daily-note and
  equation settings survived a restart.
- Pages record a creation date, groundwork for a local, opt-in recap over your
  own notebook. Pages written before this release read as "unknown" rather
  than being given a fabricated date.

### Fixed
- **Page tags and sheet count were silently lost.** Opening a page from a saved
  workspace and letting autosave run wrote both back as empty — tags gone,
  multi-sheet pages reset to one sheet. Loading a workspace builds lazy page
  stubs, and these two fields were never read back into them.
- Autosave set to "Off" no longer restarts as a zero-interval timer after
  leaving presentation mode, which fired continuously.
- Turning the full-redraw option off now restores the canvas's tuned
  `BoundingRectViewportUpdate` mode instead of downgrading to minimal updates.
- A theme-following pen colour is no longer saved and restored literally, which
  could leave white ink on a light page after a theme switch.

## [0.2.0] — 2026-07

### Added
- Ground-up graph view rework: a numpy-backed force simulation owning node
  positions, a single edge layer, and constant-size screen labels.
- Glass modal dialogs replacing the native message and input boxes.
- Empty-state animation and an icon rebrand.
- Linux installer with local hardware and session detection, plus an opt-in
  desktop launcher entry.
- Presentation mode: per-page frames, laser pointer, minimap, and pacing.
- Model-addressed undo that survives page switches.

### Fixed
- Missing `pyspellchecker` dependency.
- Installer path resolution from the checkout.

## [0.1.0]

Initial development: infinite canvas with sections and pages, pen /
highlighter / eraser / select / text tools, the interactive LaTeX equation
editor, Markdown autoformatting, notebook-wide search, PDF and media import,
the graph plotter, daily pages, rebindable shortcuts, and the glass UI.
