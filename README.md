# Krutogram for Android

Krutogram is an independent messenger client project built from a Telegram for Android codebase under the GNU GPL-2.0-or-later license.

This repository is currently in the **port/bootstrap stage**. The Android application identity has been separated from OwpenGram, but the inherited login and messaging stack is not yet connected to the Krutogram backend.

## Current status

- Android Java client based on the upstream Telegram Android codebase.
- Application ID: `com.krutogram.messenger`.
- Native screens and messaging engine are inherited and still require integration work.
- The previous OwpenGram multi-server implementation is not the Krutogram account system.
- No Krutogram APK has been built or runtime-tested from this branch yet.

## Architecture warning

The inherited client communicates with Telegram-compatible MTProto servers. The existing Krutogram backend is a FastAPI service. These protocols are not interchangeable. A native API/authentication adapter and a real messaging transport must be implemented before this client can operate as an independent Krutogram messenger.

See [KRUTOGRAM_PORT_PLAN.md](KRUTOGRAM_PORT_PLAN.md) and [KRUTOGRAM_API_CONTRACT.md](KRUTOGRAM_API_CONTRACT.md).

## Build

The project uses Gradle, Android SDK 36, NDK 27.2.12479018 and CMake 3.22.1. A compatible JDK and Android build environment are required. A build has not yet been verified in this repository branch.

Do not publish builds until exposed signing credentials have been rotated and local signing secrets have been moved out of tracked files.

## License

This project is derived from Telegram for Android and is licensed under GNU GPL v2 or later. Preserve applicable notices and meet source-distribution obligations when distributing modified binaries.
