# MEH. privacy policy

MEH. is a media center that runs on your own computer, connected to your TV. There is no MEH. server and no MEH. account: nothing you do in MEH. is sent to its authors or to anyone else.

## Signing in with Google (YouTube)

If you sign in with Google in Settings → YouTube, MEH. asks for one permission: to manage your YouTube account (`https://www.googleapis.com/auth/youtube`). It uses it only for what you do from the couch:

- liking a video, and subscribing to or unsubscribing from a channel
- listing your playlists and adding a video to one
- showing the channels you subscribe to

Google's sign-in token is kept in a file on your MEH. box that only your user can read (`~/.local/state/meh/state.json`, permissions 0600). It never leaves the box, is never shown in the interface, and is used only to call YouTube's API on your behalf. MEH. doesn't read your email, contacts or anything else in your Google account.

## Removing access

Sign out in Settings → YouTube, which deletes the token from the box, or remove MEH. at https://myaccount.google.com/permissions.

## Use of Google user data

MEH.'s use of information received from Google APIs follows the [Google API Services User Data Policy](https://developers.google.com/terms/api-services-user-data-policy), including the Limited Use requirements. Data from Google is not sold, shared, or used for advertising.

## Contact

Questions: open an issue at https://github.com/jamesreader/meh/issues.
