# Update Studio

Update Studio creates deployment packages for locally hosted web applications
from an inclusive Git commit range. Its self-contained updater validates the
target application, runs a deployment recipe, and verifies application health.


## Features

- Browse up to 500 recent commits and select an inclusive start/end range.
- Export exact committed file versions rather than dirty working-tree copies.
- Optionally include the complete current `public/build` directory, even when
  it is ignored by Git.
- Create a complete application package with the current `vendor` and
  `node_modules`, while excluding local `.env` files, local config, uploads, and storage data.
- Produce a verified ZIP, paste-ready extracted folder, and deletion manifest.
- Generate a self-contained Windows updater EXE with an embedded payload.
- Use Laravel, Laravel + Reverb, Node.js, generic PHP, static, or custom recipes.
- Preserve deployment-owned data such as `.env`, storage, uploads, and SQLite.
- Detect migrations and changed Composer/npm dependency files.
- Validate required `.env` names without transmitting their values.
- Run an HTTP health check and restore application files on failure.
- Record installed-version metadata and export timestamped deployment logs.
- Stream package generation and deployment command output in live log panels.
- Check Laravel readiness, its storage link, and configured local services.
- View and copy `php artisan about` output in a themed diagnostics modal.
- Prefill the client's application destination while keeping it editable.
- Generate the updater interface in English or Arabic.
- Let the operator choose the deployed application directory at install time.
- Back up every file that will be replaced or deleted before applying changes.
- Restore automatically if installation fails and support manual latest-update
  rollback.
- Reject paths that attempt to escape the selected installation directory.

## Download

Download `UpdateStudio.exe` from the latest GitHub release. Run it and pick the Git repository to package; it remembers your projects.

## Running from source

Requirements:

- Windows 10 or Windows 11
- Python 3.11+
- Git available on `PATH`

```powershell
git clone https://github.com/JawadYzbk/update-studio.git
cd update-studio
python -m pip install -r requirements.txt
python update_package_gui.py
```

You can also double-click `launch.bat`.

## Creating a package

1. Pick the **Project** at the top (or **Open…** a Git repository). Its saved
   settings load automatically.
2. **Which client, and where is it installed?** Pick the **Client** (a deployment
   target of this project, for example an office or a server; **+ New** adds one,
   **Edit…** renames it and sets its install folder, installer language and
   offline mode, **Remove** deletes it with its history) and its install folder. The window shows what that client last
   received and preselects **From** right after it (see *Client release history*).
   When the install folder is on this computer and holds an Update Studio
   install, its recorded commit is used instead, and the window shows what is
   installed (version, commit, date) next to what the package will contain.
3. **What goes in the package?** Adjust the inclusive **From** / **To** commits,
   or use a shortcut: *After installed*, *After previous release*, *After
   client's last release*, *Latest commit only*. The summary lists the commits, changed files,
   new migrations and warnings. The version is read from the repository (see
   below).
4. **Output:** choose the folder and the switches:
   - **Small update file:** one small `.usupdate` file once the client has the
     updater, otherwise one self-contained EXE (see *Small update files*).
   - **Always build the EXE:** the updater with this update inside (about 30 MB).
   - **Extracted folder:** a paste-ready copy of the files.
   - **Include public/build:** ship the current frontend build, even if ignored.
   - **Complete app:** every committed file plus the current root `vendor` and
     `node_modules`, without local `.env`, config, uploads or storage data.
5. Select **Generate release**.

Rarely changed deployment settings live in **Project settings**: application
name, recipe, installer language, version `.env` variable, required `.env`
names, extra before/after commands, protected paths (a rule + path per row),
required services (name, host, port per row) and the health URL and status.

### Per-project preferences

Every setting above, plus the output folder, the switches, the clients and
their release history, is saved per project and restored when the project is opened. They are
stored per user, outside the repository, in `%APPDATA%\UpdateStudio\projects.json`
(a project is keyed by its repository path, and found again through its git
remote when the folder moves). Set `UPDATE_STUDIO_CONFIG_DIR` to use another
folder.

### Client release history

Every generated package is recorded for the selected client in the **History**
tab: date, From → To commits, version, file and migration counts, the output
path, and a status. Update Studio usually cannot see the client's machine, so
the status starts as *Generated*; mark it **Installed** or **Failed** once you
hear back, and add deployment notes or user feedback with **Notes…**. **Delete**
removes a record, optionally together with its package files on disk.

The client's last release is its newest *Installed* package, or, when none is
marked, its newest package not marked *Failed*. The next package for that client
starts right after it, so a failed or never-installed package is not skipped.

Each History card also has **Rebuild** and **Folder**:

- **Rebuild** builds the same commits and version again, with the client's
  current settings and this Update Studio version, for example after an Update
  Studio fix or when the package files were deleted (the card then says *files
  missing*). The record is updated in place and set back to *Generated*, with a
  "Rebuilt" note; the old files are kept.
- **Folder** opens the folder that holds the package.

### Send to all clients

**Send to all clients** builds the selected **To** for every client of the
project, each starting right after that client's own last release and using its
own settings (offline, language, install folder, EXE or small update file). Each
client's files go to its own folder inside the output folder, and each package is
recorded in that client's History. Before anything is built, a confirmation lists
what each client will get. Clients are skipped, with the reason, when they:

- are already at that commit;
- are turned off (**Active client** in **Edit…**; for clients you no longer update);
- have no usable release recorded yet (none, or only failed ones): send them a
  package on their own first, so their starting point is known;
- have a last release that is not in the repository or not on the way to **To**.

If one client's package fails, the others are still built; the summary says
which failed.

### Clients overview

The **Clients** tab lists every client of the project: what it has installed,
the package sent and waiting for confirmation, and how many commits it is behind
the selected **To** (or *up to date*). Inactive and offline clients are marked.
**Installed** confirms a client's waiting package, **History** opens that
client's history, and **Mark all sent as Installed** confirms every waiting
package at once (after listing them).

### Release notes

Every package comes with `<package>-release-notes.txt` to send with it, in the
client's installer language. It lists the commits of the range as *New* (`feat`),
*Fixes* (`fix`), *Improvements* (`perf`) and *Other changes* (subjects that are
not Conventional Commits), with the type prefix removed. Internal commits
(`chore`, `ci`, `build`, `test`, `docs`, `style`, `refactor`, `revert`) are left
out. New migrations are mentioned, with a note that the database is backed up
first when the installer runs `artisan migrate`.

Clients and their history are stored with the project's preferences (below).
Projects saved by earlier versions become a client named *Default* with their
install folder and last generated package.

### Offline clients

Mark a client **Offline** (in **Edit…**) when its machine has no internet,
Composer or npm. Its packages then always include `public/build`, the installer
leaves out every `composer` / `npm` command, and when `composer.json` or
`composer.lock` changed in the range, the changed Composer packages are shipped
instead of running Composer on the client:

- Update Studio runs `composer install --no-dev --optimize-autoloader --no-scripts`
  on a copy of the **To** commit (Composer is needed on the packaging computer).
- Only the packages whose version or reference changed since the client's base
  commit are packaged, plus `vendor/composer` and `vendor/autoload.php`. Each of
  those folders is replaced as a unit; packages removed from `composer.lock` are
  deleted. The rest of `vendor` is left alone.
- Before changing anything, the updater checks that every package it does not
  ship is installed on the client at the expected version (from the client's
  `vendor/composer/installed.json`). Otherwise it stops with the list of
  differences; send a **Complete app** package to that client once.

### Small update files

A self-contained EXE carries Python and the interface (about 30 MB) with every
update. With **Small update file**, each client still gets exactly one file:

- A client that does not have the current updater yet (no package marked
  *Installed* that used it) gets one self-contained EXE. When it runs, it also
  saves itself as the client's updater in `%LOCALAPPDATA%\UpdateStudio\Updater`
  and opens `.usupdate` files with it (a per-user file association, no
  administrator rights).
- Once that package is marked **Installed** in the History tab, the next
  packages for that client are small `<package>.usupdate` files, about the size
  of the changed files. The client double-clicks the file to install it. The
  updater also opens a file dropped on it, or the newest `.usupdate` in its folder.

Each file records the updater version it needs and a SHA-256 of its payload. An
older updater refuses it and asks for a new one, and a damaged file is refused.
When the updater itself changes version, the next package is again one EXE that
updates the client's saved updater. **Always build the EXE** forces the
self-contained EXE. Projects saved before this feature switch to small files.

### Version

The version is taken from the repository for the selected end commit: a
`vX.Y.Z` tag on it, `X.Y.Z+N.gSHA` for commits after a tag, or `version` in
`package.json` / `composer.json`. The field is locked when one is found and
only typed by hand for repositories without any version.

The optional default app destination must be an absolute path. Generated
updaters open with that destination prefilled, so a client can install directly
or choose another folder. Installer language is selected per package; English
and deployment-focused Arabic are currently available.

Arabic installers embed [Noto Sans Arabic](https://notofonts.github.io/noto-docs/specimen/NotoSansArabic/)
and register it privately for the updater process. The font remains licensed
under the SIL Open Font License 1.1 included at `assets/fonts/NotoSansArabic-OFL.txt`.

When **Exclude build** is disabled, Update Studio appends every current file
under `public/build` to the package. This is intentional because build outputs
are commonly ignored by Git. The updater backs up the installed `public/build`,
removes it, then installs the packaged build so stale hashed assets cannot remain.

## Deployment and rollback behavior

The generated updater compares the installed deployment with the package,
validates the environment and Laravel readiness, then creates:

```text
<installation>/.update_backups/<package-id>/
```

The recipe enters maintenance mode when applicable, installs files, runs
dependency and migration commands, rebuilds caches, exits maintenance, and
performs the health check. Any failure restores application files. Database
migrations are never automatically reversed; the failure and deployment log
warn when manual database review may be required. That warning appears only
when `php artisan migrate` actually reached the database; a migrate that
crashes while Laravel boots reports that no migrations were run.

For Laravel applications (the Laravel recipes, or any recipe such as Custom
when the installation has `artisan` and `bootstrap/cache`, e.g. offline clients
without Composer or npm), the updater deletes Laravel's cached bootstrap files
(`bootstrap/cache/*.php`: config, services, packages, routes, events) right
after installing the files and before any artisan command runs. With a cached
config, Laravel reads its service providers from the cache instead of
`bootstrap/providers.php`, so an update that removes a provider would otherwise
crash every artisan command, `migrate` and `optimize:clear` included. The files
are deleted directly, without booting Laravel. `php artisan optimize` rebuilds
them later in the recipe. If the update fails and is rolled back, the restored
application runs uncached until `php artisan optimize` runs again.

Before installation, the updater shows every recipe command as a checkbox.
Composer, migrations, npm install, and frontend build are selected only when
the detected package changes require them, and can still be overridden.

The application version must be valid SemVer (for example `2.7.0`). During
deployment it replaces an existing version value in `.env`. The variable name
is configurable in Studio and defaults to `APP_VERSION`. The updater does not
add the variable when absent and restores its old value on rollback.

### Install folder from the registry

An application's own installer can record where it is installed, so the person
updating does not have to find the folder. The updater looks for the string value
`InstallPath` under

```text
HKEY_LOCAL_MACHINE\SOFTWARE\UpdateStudio\Applications\<application name>
HKEY_CURRENT_USER\SOFTWARE\UpdateStudio\Applications\<application name>
```

in that order, where `<application name>` is the project's **Application name**
in Project settings. When the folder exists, the updater opens with it filled in,
in place of the client's default destination; the person installing can still
choose another folder. After a successful update the updater writes `Version`,
`Commit`, `UpdatedAt` and `UpdatedBy` to that same key, when its `InstallPath` is
the folder it updated and the user may write the key. Clinexa's Windows setup
creates this key.

Reading the key needs updater version 4, so the first package after this change
is again a self-contained EXE.

### Version check

Each package records the commit the client must have for it to apply (the
commit just before **From**). Before changing anything, the updater compares it
with the installed commit in `.update_studio/deployment.json`:

- a different installed version: the updater explains that installing would mix
  two versions and changed nothing; the person installing can still choose
  **Install anyway** (the default answer is No);
- the update is already installed: it says so and changes nothing.

Installations without a record (installed before Update Studio) and **Complete
app** packages, which fit any version, are not checked.

### Interrupted updates (power cuts)

While an update runs, the updater keeps `.update_studio/update-in-progress.json`
(written to disk immediately, and updated at each stage). Only a successful
update or a completed rollback removes it. If the power goes off or the computer
crashes during an update, the marker is still there next time: the updater says
the previous update did not finish and offers to restore the application. That
puts back the files from the update's backup, restores the database if the
update had reached the migrations, clears Laravel's cached bootstrap files and
takes the application out of maintenance mode. No new update installs until
that is done. An update that had finished before the cut is left as it is.

### Database backup

When the installer will run `php artisan migrate`, it first backs up the
database, right after maintenance mode starts and before any file changes, so
the backup matches the installed code:

- MySQL / MariaDB: `mysqldump --single-transaction` (found on `PATH` or in the
  WAMP, Laragon or XAMPP folders). The connection comes from `.env`; the password
  is passed in a temporary option file, never on the command line. If the dump
  fails, the update stops before changing anything.
- SQLite: the database file is copied.
- When `spatie/laravel-backup` is installed, `php artisan backup:run --only-db`
  also runs, so the application's own backups get a copy as well.

Backups are kept in `.update_studio/db-backups/` (the last five). If the update
fails after the migrations touched the database, the database is restored from
that backup after the files are rolled back (tables created by the failed
migrations are dropped first). **Rollback latest** offers the same restore.

Successful deployments write `.update_studio/deployment.json` and a timestamped
log below `.update_studio/logs/`. **Rollback latest** restores the newest backup.

## Building the Windows executable

```powershell
build.bat
```

The executable is written to `dist\UpdateStudio.exe`.

## Tests

```powershell
python -m unittest discover -s tests -v
```

The tests cover packaging, dependency/migration analysis, protected local data,
environment checks, metadata/log creation, health-check rollback, and retry.

## Security model

- Files are sourced from the selected Git commit, except an explicitly included
  working-tree `public/build` directory.
- ZIP contents are verified against the selected file list.
- Installation and rollback paths are resolved and checked to remain within the
  chosen installation root.
- Existing files are backed up before the first deployment mutation.
- Package creation never modifies the source repository.

## License

[MIT](LICENSE)
