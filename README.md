# Native iOS build runner

Manual GitHub Actions workflow for compiling a completed Unity Xcode export.
This repository contains build tooling only. It does not contain game source,
assets, Unity installers, signing credentials, or an installable game.

Run `Native iOS build` with `mode=probe` to inspect the installed Xcode, iPhoneOS
SDK, memory and disk. This mode needs no build input. The runner is the standard
`macos-26-intel` image. No larger or self-hosted runner is selected.

`mode=native-check` compiles Objective-C++ plugins from an unpublished draft
against the iPhoneOS SDK for arm64/iOS 15. The draft manifest must have kind
`ios-plugin-check`, and `check-files.json` lists the `.mm` files in that input.
This checks native compilation only; it does not link or run the game. Results
and compiler logs return to the same draft. No Unity module is downloaded.

For `mode=build`, supply an unpublished draft release ID with a verified
`input.json` manifest and numbered input parts. Only a successful Unity export
containing Menu, Main and Tutorial is accepted. The workflow never downloads
Unity or its platform modules. Xcode compiles Release/iphoneos/arm64 with two
workers. It checks native binary architecture, application identity and game
data before packaging an explicitly unsigned IPA, which needs signing through
an installation tool before use.

Input, IPA parts, build receipts and detailed logs remain assets of the same
unpublished draft. The workflow refuses published releases. Do not publish the
draft: doing so exposes its attachments. Public Actions logs contain the runner
and job status; detailed game build output is redirected to files in the draft.
People with write access and the workflow token can access draft attachments.

The workflow runs only on manual dispatch and serializes builds. A failed run
returns diagnostics and does not report an IPA. A successful native build is
not a real-device gameplay or performance test.
