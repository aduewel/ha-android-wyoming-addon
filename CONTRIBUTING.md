# Contributing

Thank you for contributing to **Android Wyoming Voice Bridge**!

## Pull Request Workflow

All changes to `main` should go through a Pull Request:

1. Create a feature or fix branch from `main`:
   ```bash
   git checkout -b fix/my-change
   ```
2. Make your changes and run the unit tests locally:
   ```bash
   # Python add-on tests
   python3 -m unittest discover -s android_wyoming/tests -v

   # Android unit tests & debug APK build
   cd android-app && ./gradlew testDebugUnitTest assembleDebug
   ```
3. Push your branch and open a Pull Request against `main`.
4. Ensure all CI checks pass before merging:
   - **Tests** (`tests.yaml`): Python and Android unit tests.
   - **Builder** (`builder.yaml`): Debug APK and multi-arch container builds.
   - **Dependency Review** (`dependency-review.yaml`): Vulnerability and license check.

## Device Performance & Compatibility Feedback

We are very interested in performance and reliability reports across different Android devices (STT/TTS latency, memory usage, USB/Doze stability). Please share benchmarks or add your device to [docs/COMPATIBILITY.md](docs/COMPATIBILITY.md) via PR or GitHub Issue.

## License Policy

This project is licensed under the **Apache License 2.0** (see [LICENSE](LICENSE) and [NOTICE](NOTICE)).

- New dependencies must be compatible with Apache 2.0 (e.g. Apache-2.0, MIT, BSD-2-Clause, BSD-3-Clause, ISC).
- Copyleft licenses (`GPL-*`, `AGPL-*`, `LGPL-*`) are blocked by the `Dependency Review` PR check.
- Remember to keep **Dependency graph** enabled in the GitHub repository settings (*Settings → Code security and analysis*) so `dependency-review-action` can inspect PR dependency changes.
