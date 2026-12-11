# Security policy

## Supported versions

Only the latest release gets security fixes. During the beta that's the
newest 0.x release.

## Reporting a vulnerability

Please report security problems privately, not in a public issue. Use
GitHub's **private vulnerability reporting**: the repository's **Security**
tab, then **Report a vulnerability**.

Useful details:
- what an attacker could do
- the steps to reproduce it
- your Anki version and operating system
- whether it needs a specially crafted file, add-on configuration or another
  add-on

You'll get an acknowledgement within a week. Fixes are released as soon as
practical, and reporters are credited unless they prefer not to be.

## Scope

Anki Bully runs inside Anki, with Anki's permissions. In scope, for example:

- anything that sends data off your computer (the add-on makes no network
  requests)
- anything that stores or logs card content, deck names, card IDs, profile
  names or custom message text
- anything that reads or writes files outside the add-on's own folder,
  except a CSV export you chose
- message text being interpreted as markup or code
- data from one Anki profile reaching another
- deleted focus data reappearing

Anki itself, Qt, and your operating system's speech or notification services
are out of scope; please report those to their projects.
