# Plan: from a tool to an app

The aim is that printing takes one step: no terminal, no connecting, and no retyping.

| Problem | Answer | Where |
| --- | --- | --- |
| Starting it needs a terminal command | A Mac app you open like any other. It runs the service, stays in the menu bar, and can open at login | `mac/`, `Install Thermal.command` |
| The printer sleeps, so prints fail | Prints wait in a queue and come out when the printer wakes | `print_queue.py` |
| Connecting always took 20 seconds or more | Stop searching the moment the saved printer appears | `transports/luck.py` |
| Setting up a printer takes several steps | On first run, search by itself and connect if there is only one | `web/app.js` |
| Prints have to be typed again | Print again, edit, or save anything in Recent Prints | `history.py` |
| A blank page is hard to start from | A gallery of ready-made prints | `web/gallery.js` |
| Content usually starts in another app | Services menu, clipboard, and files dropped on the icon | `mac/Thermal.swift` |
| Phone and computer had different text settings | Settings are stored with the service | `config.py` (`web_prefs`) |

## Decisions

- **The app is built on your Mac.** A downloadable app would need a paid Apple developer account to
  open without warnings.
- **Only failures before printing starts are retried.** A print that stops halfway may have used
  paper, so repeating it is left to you.
- **The queue is kept in memory.** Prints that come out days later, after a restart, would be a surprise.
- **Websites cannot start prints.** There is no `thermal://` link, because any page could open one.

## Not done

- **Printing from the phone without the computer.** iPhone browsers cannot use Bluetooth, so this needs
  a native iPhone app.
- **Scheduled prints**, such as a daily plan every morning. The queue makes this straightforward to add.
