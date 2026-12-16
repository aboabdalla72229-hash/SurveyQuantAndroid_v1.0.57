#!/usr/bin/env bash
# SurveyQuant V235 Android emulator acceptance test.
# Run this as one Bash process from android-emulator-runner.
set -Eeuo pipefail

RUNNER_TEMP_DIR="${1:?Usage: sq235-emulator-test.sh <runner-temp-directory>}"
RELEASE_DIR="$RUNNER_TEMP_DIR/v235-release"
APK="$RELEASE_DIR/SurveyQuant_v1.0.235_FREE_ANDROID.apk"
STATUS="$RELEASE_DIR/emulator-status.txt"

mkdir -p "$RELEASE_DIR"
: > "$STATUS"

capture_failure() {
  local rc=$?
  if (( rc != 0 )); then
    if ! grep -q '^V235=FAIL' "$STATUS" 2>/dev/null; then
      printf 'V235=FAIL_EMULATOR_SCRIPT_EXIT_%s\n' "$rc" > "$STATUS"
    fi
    adb logcat -d -v time > "$RELEASE_DIR/logcat-emulator-script-failed.txt" 2>/dev/null || true
    adb devices -l > "$RELEASE_DIR/adb-devices-on-failure.txt" 2>&1 || true
    printf 'ERROR: emulator acceptance script failed with exit code %s\n' "$rc" >&2
  fi
}
trap capture_failure EXIT

fail() {
  local code="$1"
  shift
  printf 'V235=%s\n' "$code" | tee "$STATUS" >&2
  printf 'ERROR: %s\n' "$*" >&2
  exit 1
}

[[ -s "$APK" ]] || fail FAIL_SIGNED_APK_MISSING "Signed V235 APK is missing: $APK"

AAPT="$(command -v aapt || true)"
if [[ -z "$AAPT" ]]; then
  for candidate in \
    /usr/local/lib/android/sdk/build-tools/35.0.0/aapt \
    "${ANDROID_SDK_ROOT:-/nonexistent}/build-tools/35.0.0/aapt" \
    "${ANDROID_HOME:-/nonexistent}/build-tools/35.0.0/aapt"; do
    if [[ -x "$candidate" ]]; then
      AAPT="$candidate"
      break
    fi
  done
fi
[[ -n "$AAPT" && -x "$AAPT" ]] || fail FAIL_AAPT_NOT_FOUND "Android aapt tool was not found."

"$AAPT" dump badging "$APK" > "$RELEASE_DIR/v235-emulator-badging.txt"
PACKAGE="$(sed -n "s/^package: name='\([^']*\)'.*/\1/p" "$RELEASE_DIR/v235-emulator-badging.txt" | head -n 1)"
ACTIVITY="$(sed -n "s/^launchable-activity: name='\([^']*\)'.*/\1/p" "$RELEASE_DIR/v235-emulator-badging.txt" | head -n 1)"
[[ -n "$PACKAGE" ]] || fail FAIL_PACKAGE_ID_MISSING "Could not extract Android package ID from APK."
[[ -n "$ACTIVITY" ]] || fail FAIL_LAUNCH_ACTIVITY_MISSING "Could not extract launch activity from APK."

printf 'APK: %s\nPACKAGE: %s\nACTIVITY: %s\n' "$APK" "$PACKAGE" "$ACTIVITY" \
  | tee "$RELEASE_DIR/emulator-test-identity.txt"

adb wait-for-device
BOOT=""
for i in $(seq 1 120); do
  DEVICE_STATE="$(adb get-state 2>/dev/null | tr -d '\r\n' || true)"
  if [[ "$DEVICE_STATE" == "device" ]]; then
    BOOT="$(adb shell getprop sys.boot_completed 2>/dev/null | tr -d '\r\n' || true)"
    [[ "$BOOT" == "1" ]] && break
  fi
  sleep 2
done
[[ "$BOOT" == "1" ]] || fail FAIL_EMULATOR_BOOT "Emulator did not reach sys.boot_completed=1."

echo "PASS: Android emulator boot completed."

"$AAPT" dump permissions "$APK" > "$RELEASE_DIR/permissions.txt"
adb uninstall "$PACKAGE" >/dev/null 2>&1 || true
adb install "$APK" > "$RELEASE_DIR/install.txt" || fail FAIL_APK_INSTALL "adb install failed."

adb shell dumpsys package "$PACKAGE" > "$RELEASE_DIR/package-before-grant.txt"
: > "$RELEASE_DIR/permissions-granted.txt"
for permission in android.permission.CAMERA android.permission.POST_NOTIFICATIONS; do
  if grep -Fq "$permission" "$RELEASE_DIR/permissions.txt"; then
    if adb shell pm grant "$PACKAGE" "$permission" >/dev/null 2>&1; then
      printf 'GRANTED: %s\n' "$permission" >> "$RELEASE_DIR/permissions-granted.txt"
    else
      printf 'WARN: could not grant %s on emulator; continuing startup test.\n' "$permission" \
        | tee -a "$RELEASE_DIR/permissions-grant-warnings.txt"
    fi
  fi
done
adb shell dumpsys package "$PACKAGE" > "$RELEASE_DIR/package-after-grant.txt"

adb logcat -c
if ! timeout 60s adb shell am start -W -n "$PACKAGE/$ACTIVITY" \
  > "$RELEASE_DIR/launch.txt" 2>&1; then
  cat "$RELEASE_DIR/launch.txt" >&2 || true
  fail FAIL_ACTIVITY_MANAGER_LAUNCH "Activity Manager could not launch $PACKAGE/$ACTIVITY."
fi
grep -Eq '^Status: ok$' "$RELEASE_DIR/launch.txt" \
  || fail FAIL_ACTIVITY_MANAGER_STATUS "Activity Manager did not return Status: ok."

PID=""
for i in $(seq 1 30); do
  PID="$(adb shell pidof "$PACKAGE" 2>/dev/null | tr -d '\r\n' || true)"
  [[ -n "$PID" ]] && break
  sleep 1
done
[[ -n "$PID" ]] || fail FAIL_APP_DID_NOT_START "App process did not appear after launch."

STABILITY_SECONDS="${SQ235_STABILITY_SECONDS:-45}"
[[ "$STABILITY_SECONDS" =~ ^[1-9][0-9]*$ ]] || fail FAIL_TEST_CONFIGURATION "Invalid SQ235_STABILITY_SECONDS value."
for i in $(seq 1 "$STABILITY_SECONDS"); do
  CURRENT_PID="$(adb shell pidof "$PACKAGE" 2>/dev/null | tr -d '\r\n' || true)"
  [[ -n "$CURRENT_PID" ]] || fail FAIL_APP_EXITED "App process exited during the ${STABILITY_SECONDS}-second stability check at second $i."
  sleep 1
done

adb shell dumpsys activity activities > "$RELEASE_DIR/activities.txt"
adb logcat -d -v time > "$RELEASE_DIR/logcat.txt"
adb logcat --pid="$PID" -d -v time > "$RELEASE_DIR/app-logcat.txt" 2>/dev/null || true

# Android may shorten a fully qualified component in dumpsys.
# Example: com.surveyquant.app/com.surveyquant.app.MainActivity
# is commonly printed as: com.surveyquant.app/.MainActivity
RESUMED_LINES="$(grep -E 'mResumedActivity|topResumedActivity|ResumedActivity' "$RELEASE_DIR/activities.txt" || true)"
ACTIVITY_SIMPLE="${ACTIVITY##*.}"

if ! printf '%s\n' "$RESUMED_LINES" \
  | grep -F "$PACKAGE" \
  | grep -F "$ACTIVITY_SIMPLE" >/dev/null; then
  printf '%s\n' "$RESUMED_LINES" > "$RELEASE_DIR/resumed-activity-check.txt"
  fail FAIL_MAINACTIVITY_NOT_FOREGROUND "Main activity was not resumed in the foreground."
fi
printf '%s\n' "$RESUMED_LINES" > "$RELEASE_DIR/resumed-activity-check.txt"
echo "PASS: foreground activity matches $PACKAGE / $ACTIVITY_SIMPLE."

if grep -E 'FATAL EXCEPTION|Fatal signal|Force finishing activity|Fatal Exception|ANR in ' \
  "$RELEASE_DIR/app-logcat.txt" >/dev/null; then
  fail FAIL_FATAL_OR_ANR "App-specific logcat contains a fatal exception, signal, force-finish or ANR."
fi

printf 'V235=PASS\n' | tee "$STATUS"
echo "PASS: V235 installed, launched, remained alive for ${STABILITY_SECONDS} seconds, and stayed foregrounded."
