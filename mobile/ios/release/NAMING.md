# Public name for the iPhone app

**Decision (Phase 8B, 29 December 2026): Card Bully.** The owner chose it over the
8A proposal "Bully for Anki" (kept below as the record of why). **Not legal advice**;
the checks are what public records show.

What changes and what doesn't: the App Store name, the app's display name (home
screen, Settings, Local Network list) and its own text say "Card Bully". The desktop
add-on stays **Anki Bully** (on AnkiWeb, where Anki's name is usual for add-ons), and
the repository, bundle identifiers (`com.johnivanov.ankibully.companion*`), Xcode
targets, module names and the pairing protocol keep their names, so nothing about
pairing or upgrading changes.

## Checks for "Card Bully" (29 December 2026)

| Check | Result | How |
|---|---|---|
| App Store, US, UK, Canada, Australia | No app named "Card Bully" or "CardBully"; no app with both words. Closest unrelated: "Card Ladder" (sports cards). | iTunes Search API, `term=card bully`, four storefronts |
| US trademarks, exact | **No** live or dead mark "CARD BULLY" or "CARDBULLY". | USPTO trademark search (tmsearch.uspto.gov) API, word-mark phrase query; the same query finds 19 ANKI and 955 BULLY marks, so it works |
| US trademarks, related | No mark combining BULLY with CARD, STUDY or FOCUS. 260 live BULLY marks; in software and education classes (9, 41, 42) they coexist as "X BULLY" (for example MIND BULLY, TINY BULLY, BULLY DRILLS). Take-Two's BULLY (classes 9 and 41) covers its video game. | same API |
| ANKI | **Confirmed:** ANKI is registered to Ankitects Pty Ltd (registration date 24 June 2025, classes 9 and 42). Card Bully's name and subtitle don't use it; the description uses "Anki" only to say what it works with, next to the disclaimer. | same API |
| Web | No product, company or app called "Card Bully"; the phrase appears only as an insult on a sports-card forum. | web search |
| App Store name uniqueness | Only App Store Connect can say for sure: creating the app record refuses a name in use or reserved. | owner's step (RELEASE-READINESS.md) |

**Assessment:** no conflicting app or trademark found. "Bully" alone is Take-Two's
for a game, but a two-word name in Education and Productivity, with a flashcard icon,
is a different mark in a crowded field of coexisting "X BULLY" marks. Low risk.
Before registering "Card Bully" as a trademark of your own, or if anyone objects, a
trademark lawyer's clearance search is the authority. "Study Bully" (an Education app
with a similar idea) is a different name; Card Bully's icon and subtitle keep them
apart.

The disclaimer (below) appears in the App Store description, the app's About section
and on every page of `site/`.

---

## Phase 8A record: the "Bully for Anki" proposal

### What was checked

| Check | Finding | Source |
|---|---|---|
| App Store, exact and close names (US storefront search API) | No app named "Bully for Anki", "Anki Bully", "Card Bully", "Review Bully", "Deck Bully", "Cram Bully" or "Flashcard Bully". **"Study Bully"** exists (Education, December 2026): "a productivity and accountability app designed to help students stay focused". | `itunes.apple.com/search` |
| App Store name uniqueness | Names must be unique, and only App Store Connect can say for sure: creating the app record refuses a name in use. Search can't see reserved, unreleased names. | App Store Connect |
| "Anki" | Ankitects Pty Ltd has applied for or registered ANKI as a trademark (a US publication notice dated 30 April 2025, classes 9 and 42, is reported on Reddit; not checked in USPTO records). Anki's own FAQ calls apps such as AnkiApp and Anki Pro "knockoffs" because "using Anki in the name implies that they will function with the other Anki clients, which they do not". Both have since renamed (AlgoApp, Noji). | [Anki knockoffs FAQ](https://docs.ankiweb.net/faqs/anki-knockoffs.md); [r/Anki](https://reddit.birdcat.cafe/r/Anki/comments/1kdcdu4/looks_like_anki_trademark_will_be_registered_on); [Anki forum](https://forums.ankiweb.net/t/question-about-api-access-naming-anki-cards-in-external-app/66116) |
| "X for Anki" on the App Store | Several exist (for example "Auto Cards for Anki"). That shows the pattern is tolerated, not that it's authorised. | `itunes.apple.com/search` |
| "Bully" | BULLY is a Take-Two Interactive trademark for Rockstar's game "Bully: Anniversary Edition", which is on the iPhone App Store and dominates searches for "bully". | [App Store listing](https://apps.apple.com/us/app/-/id1148321705) |
| App Review | Guideline 5.2.1: don't use protected third-party material, including trademarks, in the app name or metadata without permission; Apple can ask for proof of authorisation. | App Review Guidelines |

### Assessment

- **"for Anki" is truthful compatibility, but it only works with Anki on a
  computer.** The app works only with the Anki Bully add-on running in the desktop
  version of Anki. It doesn't work with AnkiMobile, AnkiWeb or AnkiDroid. That's
  exactly the "implies it works with the other Anki clients" concern in Anki's FAQ,
  in a milder form. Ankitects has acted against names that suggest affiliation.
- **Risk of an App Review question:** moderate. A reviewer may ask for permission
  from Ankitects because "Anki" is in the name. Without permission, the fix would be
  a rename, and changing the name after launch costs the listing's history.
- **"Bully":** low legal risk in a different category (Education or Productivity,
  not Games), but poor search discoverability, because Rockstar's game owns the word
  on the App Store. "Study Bully" is a similar idea. The word can also read as
  endorsing bullying to someone who sees only the name; the subtitle and icon have
  to make the joke clear.
- **The desktop add-on is called "Anki Bully"** (on AnkiWeb, Anki's own add-on
  site, where Anki's name is usual). Matching names help users find the pair.

### Recommendation

1. **Ask Ankitects first** (draft below). If they're fine with "Bully for Anki",
   use it with the disclaimer. That's the best name for users.
2. **If there's no answer before submission, or the answer is no:** use a name
   without "Anki" and mention compatibility only in the subtitle or description,
   for example **"Card Bully"** with the subtitle "Study accountability for Anki
   users". It keeps the joke and the link to the add-on, and the App Store has no
   app with that name.
3. Whatever the name: the disclaimer below goes in the App Store description, the
   app's About section (added in Phase 8A) and the privacy policy.

### Alternatives (checked against App Store search, 29 December 2026)

| Name | No app with this name | Notes |
|---|---|---|
| Card Bully | ✓ | Recommended fallback. Flashcards plus the add-on's tone; no third-party mark. |
| Review Bully | ✓ | "Review" is Anki's own word for a study session; less clear to newcomers. |
| Deck Bully | ✓ | Fine; "deck" is generic. |
| Cram Bully | ✓ | Funny, but suggests cramming, which spaced repetition is meant to avoid. |
| Study Nag | ✓ | Drops "bully" entirely if App Review or parents object to the word. |
| Study Bully | ✗ | Taken (Education, 2026). |

## Disclaimer text

Short (App Store description, About):
> Card Bully is an independent, unofficial companion for the Anki Bully add-on. Not made by,
> affiliated with or endorsed by Anki, AnkiMobile or Ankitects. Anki is a trademark
> of Ankitects Pty Ltd.

## Draft message to Ankitects (8A; not needed for "Card Bully")

Their contact options are listed at <https://apps.ankiweb.net> (support or forums).

> Subject: Permission to use "for Anki" in a free companion app's name
>
> Hello,
>
> I maintain Anki Bully, a free, open-source add-on for Anki desktop that reminds
> students to get back to their reviews when they drift off. I've built an optional,
> free iPhone companion: the student pairs their phone with the add-on on their own
> computer, and if they open apps they chose as distracting during a review session,
> the add-on reminds them on the computer. No accounts, servers or data collection.
>
> I'd like to call the iPhone app "Bully for Anki", with a clear statement that it
> isn't made by, affiliated with or endorsed by Anki or Ankitects, and that it works
> only with the Anki Bully add-on on Anki desktop (not AnkiMobile or AnkiWeb). If
> you'd rather I didn't use "Anki" in the name, I'll use another name and mention
> Anki only in the description.
>
> The code is at https://github.com/johnivanov04/Anki-Bully.
>
> Thank you,
> `<your name>`
