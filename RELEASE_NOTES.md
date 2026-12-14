# Rodeo Control v2026.12.14a

A small update to v2026.12.10a: re-ride stock rows no longer hold up round money, and two fixes to the new look. Your rodeo database upgrades itself the first time this version starts; nothing is removed or renamed, and no XML tags change.

## Re-ride stock (RR rows)

- Imported draws bring their re-ride stock (the **RR** rows with an animal and nobody on it) in **marked as re-ride stock**: an orange **RR** shows where the draw number goes, and the **RR** button at the end of the row is lit.
- **While nobody is on an RR row, it doesn't hold up the round.** Round money pays as soon as everyone else has a result. Type a rider's name into it and it counts like any other row until it's ridden.
- Click the **RR** button on any row to mark it as re-ride stock (for example a blank row you added yourself), or click a lit one to make it a normal row again. It's disabled on a locked round, the same as delete.
- **Rodeos you've already imported** are fixed automatically: blank, un-numbered, unscored rows (how RR rows were imported before) are marked as re-ride stock the first time this version opens them.
- Who's Up **Next** still stops on RR rows, so a re-ride can be called up the usual way.

## Fixes

- **The pinned Current Contestant panel no longer shakes** when you scroll to the point where it pins under the tabs. The rows below it stay put as it shrinks and grows.
- **No more font flash when switching rounds or events.** The headings' font is loaded before the page draws and kept by the browser, so pages no longer show the computer's standard font for a moment first. (The first page you open after updating loads it once.)

## Installing and updating

- **From v2026.12.10a:** update from **Settings → Updates** as usual. No new packages, so there's no need to run the install script again.
- **From v2026.09.06d or earlier:** read the v2026.12.10a release notes first. That version added JudgeDesk, which needs one new package: run `install.bat` (Windows) or `./install.sh` (Mac/Linux) again after updating. On Mac/Linux, if `./run.sh` then says *permission denied*, run `chmod +x run.sh install.sh` once in the Rodeo Control folder.
