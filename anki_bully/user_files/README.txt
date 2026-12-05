Anki keeps this folder when the add-on is updated, never syncs it, and moves
it to the Trash when the add-on is removed.

Anki Bully stores data here only if you turn it on (Tools > Anki Bully >
Settings > Your data):

  profile-key.salt                   random; keeps profile folders apart
  profiles/<key>/analytics.sqlite3   focus analytics (per-session totals)
  profiles/<key>/timings.sqlite3     remembered learned timings

<key> is derived from the profile name without revealing it. Nothing here
contains card content, deck names, card IDs, message text or other apps.
Delete focus data or reset learned timings from the Your data tab.
