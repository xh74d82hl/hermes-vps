# Google OAuth: Testing to Production and Reauthorization

## When to Use

Use when an OAuth app is in Testing and its refresh token expires, when publishing an app, or when a user asks whether an existing token will become permanent automatically.

## Procedure

1. Confirm the project and OAuth client being used by Hermes. Do not create a second client or change scopes unless the user requests it.
2. In Google Cloud Console open <https://console.cloud.google.com/auth/audience>, select the project that owns the OAuth client, and go to **Google Auth Platform → Audience**. Keep the audience **External** for a personal Google account; **Internal** is only for an eligible Workspace organization.
3. In **Publishing status**, choose **Publish app** and confirm. Verify that the status reads **In production**. Production publication and Google app verification are different: sensitive scopes may still show an unverified-app warning or require Google's verification process.
4. After publication, start a fresh OAuth authorization using the setup script, with the same service scope set the user needs:

   ```bash
   $GSETUP --auth-url --services all --format json
   ```

   Send the exact `auth_url` from the result as one line. Do not claim the pre-existing refresh token has been upgraded; a token issued in Testing retains its existing expiry behavior. The user must consent again to obtain a new token under the Production status.
5. After consent, the browser may fail to load the local callback at `http://localhost:1`; that is expected. Ask for the entire callback URL from the address bar, which should be `http://localhost:1/?code=...&scope=...&state=...`, or just the authorization code. Exchange it with:

   ```bash
   $GSETUP --auth-code "USER_CALLBACK_URL_OR_CODE" --format json
   $GSETUP --check
   ```

   Confirm `AUTHENTICATED` before saying the reconnection succeeded. Future refreshes are automatic.

## Pitfalls

- Do not accept an intermediate `accounts.google.com/signin/oauth/v3/consent` URL as the callback: it is not the app redirect and normally has no `code` or PKCE `state`.
- If the user shares a Google 400 page or an intermediate consent URL without `code` and `state`, treat authorization as incomplete. Do not ask them to retry that same URL; generate a fresh `--auth-url` and have them restart consent.
- If the code is expired/already used or belongs to an older authorization attempt, the setup script may return a new `fresh_auth_url`; send only that newest link and use the matching callback.
- Never repeat OAuth codes or session-bearing URLs in the reply. Pass a returned callback directly to the setup script, and do not ask the user to disclose a client secret.
