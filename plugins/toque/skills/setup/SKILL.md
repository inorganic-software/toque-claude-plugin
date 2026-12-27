---
name: setup
description: Use when someone wants to start with toque.cc or its CLI, create or store a toque API key, install or update the toque command, or when a toque command fails because TOQUE_API_KEY or the CLI is missing. Also "configura toque", "instala el CLI de toque", "dónde pongo la API key de toque".
allowed-tools: Bash(toque version) Bash(toque sms list *)
---

# Set up toque.cc

From no account to a `toque` command that works. Look at what is there, do only what is missing, and say what each step
is for. Answer in the person's language.

toque.cc sends SMS to Spanish mobiles, and only to them. The messages leave from the number assigned to the service, and
each part of an SMS costs one credit. Nothing in this setup sends a message.

## The API key never passes through this conversation

A key can send and spend credits, has no scopes, and lasts 10 years. So:

- **Never ask for it.** Tell the person why: "Don't paste your API key here: whoever reads it can send SMS and spend
  your credits. It goes from the dashboard straight to your own terminal."
- **Ask only whether it is set**, as in "Look first". Never run what would show it: `env`, `printenv`, `set`, `export`,
  `echo "$TOQUE_API_KEY"`; in PowerShell `$env:TOQUE_API_KEY` alone, `Get-ChildItem Env:` and
  `[Environment]::GetEnvironmentVariable`.
- **Never open the files that may have it, nor search in them**: `~/.config/toque/env`, a shell profile such as
  `~/.zshrc`, and the `.env` files of a project.
- **The person stores it, in their own terminal.** Not here with the `!` prefix, which puts the command and its output
  in the conversation.
- **It goes only where step 3 puts it.** Never in `settings.json`, never as an option of a command, and never in a
  project's `.env` unless git ignores that file.
- **A key that was pasted here is lost**, and so is one in a picture of the page of keys. Do not use it, not even "just
  this once", and do not repeat it. Tell them to revoke it at https://toque.cc/dashboard/apikeys, make another, and
  store that one with step 3.

## Look first

On Windows, read the last section first. Run each check by itself:

1. The key: `[ -n "$TOQUE_API_KEY" ] && echo set || echo "not set"`. In PowerShell: `[bool]$env:TOQUE_API_KEY`.
2. The CLI: `toque version`. If there is no such command, `"$HOME/.local/bin/toque" version` (in PowerShell, with `&`
   before it). It must be 0.6.1 or later.

Then go to the first step that is missing:

- The key is set: step 4 if the CLI is missing or older, and step 5 if it is there.
- The key is not set: ask whether they have an account and a key, and what check 1 says in their own terminal.
  - No account: step 1. No key, or they did not keep it: step 2. A key that is not set there either: step 3.
  - **It is set there and not here**: Claude Code was opened before the key was stored, or not from that terminal. They
    close it and run `claude` in that terminal, in this folder (`claude --continue` goes on with this conversation). If
    it was opened from the dock, a menu or an editor, they quit that program whole and open it again; if the key is
    still not set here, they run `claude` in the terminal. If a new terminal has no key, step 3 makes it last.

## Step 1. An account

It is what the messages are charged to. They sign up at https://toque.cc/auth/signup with a Google account, and buy
credits at https://toque.cc/dashboard/billing. Credits are for sending: the rest of this setup does not need them.

## Step 2. An API key

It is how a program says whose account it uses. They make it at https://toque.cc/dashboard/apikeys: one for each system,
with its name, and revoked when it is not needed. The page shows the key only once: it stays open until step 3 is done.
The page also suggests typing an export of the key. Not that: it stays in the history of the terminal. Step 3 does it.

## Step 3. The key in `TOQUE_API_KEY`

It is where the CLI and their code look for it. Give the person the lines for their system, with not one letter changed,
since they count their own, and this:

1. Open a terminal of your own, outside Claude Code, and wait for its prompt.
2. Paste all the lines at once and press Enter. (In Claude Code, `/copy` copies them: choose the block, not all.)
3. When it says `Paste the API key`, and not before, copy the key, paste it and press Enter. The key is not shown.
4. Close Claude Code, start it in a **new** terminal, and run `/toque:setup` again. It reads the environment only when
   it starts.

If the CLI is missing too, install it (step 4) before they close Claude Code: one start is then enough.

On Linux, macOS and WSL, the same lines for bash, zsh and fish:

```sh
zsh="$ZSH_VERSION" zdir="$ZDOTDIR" fish="$__fish_config_dir" bash -c '{
w=(${BASH_EXECUTION_STRING//[[:cntrl:]]/ @ }); s=${w[*]}
line="[ ! -r ~/.config/toque/env ] || . ~/.config/toque/env"
for f in ~/.{bash_profile,bash_login,profile}; do [ -r "$f" ] && break; done
to=(~/.bashrc "$f"); : "${zsh?}${zdir?}${fish?}"
[ "$zsh" ] && to=("${zdir:-$HOME}/.zshrc")
[ "$fish" ] && to=("$fish/config.fish") && line=${line/ . / source }
ask="Paste the API key, then Enter. Nothing shows. Ctrl-C stops: "
LC_ALL=C; valid="^[[:space:]]*([A-Za-z0-9._-]{100,})[[:space:]]*$"
while [ ${#s} -eq 1336 ] && read -rsp "$ask" key; do echo
  if [[ ${#key} -gt 1000 || ! $key =~ $valid ]]; then
    echo "Not an API key (${#key} characters). Nothing was changed."
    continue
  elif key=${BASH_REMATCH[1]:?} && mkdir -p ~/.config/toque &&
    cd ~/.config/toque && new=$(mktemp env.XXXXXX) &&
    echo "export TOQUE_API_KEY=$key" >"$new" &&
    { [ ! -L env ] || rm -f env; } && [ ! -d env ] && mv -f "$new" env; then
    for f in "${to[@]}"; do grep -qxF "$line" "$f" 2>/dev/null ||
      printf "\n%s\n" "$line" >>"$f" ||
      echo "Could not write in $f. Add this line to it: $line"
    done
    echo "${new:+Stored in $PWD/env. Start Claude Code in a new terminal.}"
  else rm -f "$new"; echo "Could not write ~/.config/toque/env."; fi; break
done
[ "${key+x}" ] || echo "These lines lost a piece. Paste them all again."; }'
```

They keep the key in `~/.config/toque/env`, which only that user can read, and add to the profile of the shell one line
that loads it. For a new key, the same lines again: it takes the place of the old one.

On Windows, in PowerShell:

```powershell
& {
  $ErrorActionPreference = 'Stop'
  $ask = 'Paste the API key once, then Enter. Ctrl+C stops'
  while ($true) {
    $typed = Read-Host $ask -AsSecureString
    $k = [Net.NetworkCredential]::new('', $typed).Password
    if ($k -cmatch '\A\s*[A-Za-z0-9._-]{100,1000}\s*\z') {
      [Environment]::SetEnvironmentVariable(
        'TOQUE_API_KEY', $k.Trim(), 'User')
      'Stored for your Windows user. Close every terminal window, open a'
      'new one, and start Claude Code in it.'
      break
    }
    "Not an API key ($($k.Length) characters). Nothing was changed."
  }
}
```

They keep the key in the environment of the Windows user. If Ctrl+V does not paste there, a right click does.

What can go wrong:

- `Not an API key`: nothing was changed, and it asks again. It may be one Enter too many, or these lines, which were
  still in the clipboard. A key has some 600 to 700 letters, digits, `.`, `_` and `-`: they copy it whole and
  paste it once.
- `These lines lost a piece`, an error of syntax, or a `>` that waits: the terminal was busy when they were pasted, or
  the copy was not whole. Enter does nothing: too much was pasted. Then Ctrl-C, and all the lines again at a prompt.
- The key was pasted where a command goes: it is in the history of the terminal. Revoke it and make another.
- `Could not write ~/.config/toque/env`: a folder is in its place, or it is not theirs. They move it and try again.
- `Could not write in` a profile: the key is stored but nothing loads it. That file is read-only, so another program
  may write it: they add the line that is shown where that program takes it from.
- They keep `~/.config` in git: `toque/` goes in its `.gitignore` before the key is stored.

## Step 4. The CLI

Ask before you install, in words, and wait for a yes:

- What: `toque`, the command-line client of toque.cc, which checks, sends and follows campaigns.
- From where: the public files of toque.cc, at `https://storage.googleapis.com/prod-el-toque-public-assets/cli`.
- Where to: `~/.local/bin`, for this user only and without sudo. A `toque` that is there is replaced.
- Under which terms: https://storage.googleapis.com/prod-el-toque-public-assets/cli/latest/CLI-TERMS.txt

```sh
sh "${CLAUDE_PLUGIN_ROOT}/scripts/install-cli.sh"
```

It installs only what matches its published checksum. Do not get `toque` in any other way, and do not use sudo. What it
says and what to do:

- `Add ... to your PATH`: until Claude Code is opened again, call it here as `"$HOME/.local/bin/toque"`. For new
  terminals, the person runs the line of their shell in their own:
  - zsh: `printf '\n%s\n' 'export PATH="$HOME/.local/bin:$PATH"' >>~/.zshrc`. If they have a `ZDOTDIR`, the `.zshrc` of
    that folder in its place.
  - bash: `printf '\n%s\n' 'export PATH="$HOME/.local/bin:$PATH"' >>~/.bashrc`. On macOS, `~/.bash_profile` in its
    place, or `~/.profile` if that is the one there.
  - fish: `fish_add_path ~/.local/bin`
  - Windows: "Edit environment variables for your account", and `%USERPROFILE%\.local\bin` as a new entry of `Path`.
- `Another toque ... comes first`: an older one is somewhere else. Use the full path here. They remove the old one.
- `published without checksums`: nothing is wrong on their machine, and nothing was installed. They run this setup again
  when there is a later version. An older `toque` stays as it was: it does for step 5, and campaigns need 0.6.1.
- `does not match`: once more, and if it fails again, stop there.
- `curl is needed`: they install it with the package manager of their system, and you run the installer again.
- `no binary for` or `There is no toque for`: it exists for Linux and macOS, on amd64 and arm64, and for Windows.

If there is no CLI in the end, for one of these reasons or because their company does not let them install programs, do
not look for a way round. The API does not need it: `/toque:integrate`. Campaigns do. Say that the key is set and that
it has not been tried.

## Step 5. The proof

It sends nothing: `toque version`, and then `toque sms list --limit 1`, with the full path if step 4 said so. A list, or
`No bulk SMS jobs found`, says that the key and the CLI work. Tell them so, and what they can do now: `/toque:integrate`
to send from their own code, and `/toque:campaign` to launch a campaign. A campaign looks for `toque` in the `PATH`: if
the full path was needed, they open Claude Code again in a new terminal before it.

- 401, or `authentication failed`: it is the key. If they stored another one after Claude Code was opened, they open it
  again. If not, that key is wrong or revoked, or their profile sets an older one after the line of step 3, which they
  look for, not you. A new key, with steps 2 and 3.
- `API key required`: this Claude Code has no key. Go back to "Look first".
- No answer, or no connection: it is the network, not the key.

## Windows

- With Git for Windows: all of the above. The installer runs in the Bash tool, and the key is stored with PowerShell.
- Without it, when the only shell here is PowerShell: there is no `sh`, so neither the installer nor the question that
  this plugin asks before each send can run. Say that campaigns will not be sent from here. Steps 1 to 3 and
  `/toque:integrate` do work. For campaigns, they install Git for Windows (https://git-scm.com/downloads/win), open
  Claude Code again and run `/toque:setup`.
