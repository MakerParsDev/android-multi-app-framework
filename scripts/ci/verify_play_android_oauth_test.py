"""Offline fixtures for the Play signing / Firebase OAuth gate."""

from copy import deepcopy

from verify_play_android_oauth import (
    parse_verified_signer, parse_verified_signers, select_signer_apks, validate_android_oauth, validate_play_signer_groups,
)

SHA1 = "1" * 40
SHA256 = "2" * 64
PKG = "com.example.fixture"
APP = "1:123:android:abc"
PROJECT = "fixture-project"
WEB = "123-fixture.apps.googleusercontent.com"
CONFIG = {
    "project_info": {"project_id": PROJECT},
    "client": [{
        "client_info": {"mobilesdk_app_id": APP, "android_client_info": {"package_name": PKG}},
        "oauth_client": [
            {"client_type": 3, "client_id": WEB},
            {"client_type": 1, "client_id": "123-android.apps.googleusercontent.com",
             "android_info": {"package_name": PKG, "certificate_hash": SHA1}},
        ],
    }],
}
CERTS = {"certificates": [
    {"certType": "SHA_1", "shaHash": SHA1},
    {"certType": "SHA_256", "shaHash": SHA256},
]}
SIGNER = f"Signer #1 certificate SHA-1 digest: {SHA1}\nSigner #1 certificate SHA-256 digest: {SHA256}\n"


def reject(fn):
    try:
        fn()
    except ValueError:
        return
    raise AssertionError("invalid OAuth evidence was accepted")


def check(config=None, certs=None):
    validate_android_oauth(
        CONFIG if config is None else config, CERTS if certs is None else certs,
        package=PKG, project_id=PROJECT, app_id=APP, web_client_id=WEB,
        sha1=SHA1, sha256=SHA256,
    )


def test_valid_registration():
    check()


def test_missing_sha1():
    reject(lambda: check(certs={"certificates": [CERTS["certificates"][1]]}))


def test_wrong_sha1():
    c = deepcopy(CERTS)
    c["certificates"][0]["shaHash"] = "3" * 40
    reject(lambda: check(certs=c))


def test_missing_sha256():
    reject(lambda: check(certs={"certificates": [CERTS["certificates"][0]]}))


def test_missing_android_oauth():
    c = deepcopy(CONFIG)
    c["client"][0]["oauth_client"].pop()
    reject(lambda: check(c))


def test_wrong_android_oauth_certificate():
    c = deepcopy(CONFIG)
    c["client"][0]["oauth_client"][1]["android_info"]["certificate_hash"] = "3" * 40
    reject(lambda: check(c))


def test_wrong_android_oauth_package():
    c = deepcopy(CONFIG)
    c["client"][0]["oauth_client"][1]["android_info"]["package_name"] = "com.other"
    reject(lambda: check(c))


def test_wrong_firebase_app():
    c = deepcopy(CONFIG)
    c["client"][0]["client_info"]["mobilesdk_app_id"] = "wrong"
    reject(lambda: check(c))


def test_wrong_firebase_project():
    c = deepcopy(CONFIG)
    c["project_info"]["project_id"] = "wrong"
    reject(lambda: check(c))


def test_wrong_web_oauth():
    c = deepcopy(CONFIG)
    c["client"][0]["oauth_client"][0]["client_id"] = "wrong"
    reject(lambda: check(c))


def test_placeholder_rejected():
    c = deepcopy(CONFIG)
    c["ci_placeholder"] = {"generated_by": "fixture"}
    reject(lambda: check(c))


def test_signer_ignores_source_stamp():
    assert parse_verified_signer(SIGNER + "Source Stamp Signer certificate SHA-1 digest: " + "3" * 40) == (SHA1, SHA256)


def test_missing_signer_rejected():
    reject(lambda: parse_verified_signer("Source Stamp Signer certificate SHA-1 digest: " + SHA1))


def test_multiple_signers_rejected():
    reject(lambda: parse_verified_signer(SIGNER + SIGNER.replace("#1", "#2")))


def test_matching_play_key_group():
    validate_play_signer_groups({"generatedApks": [{"certificateSha256Hash": SHA256}]}, SHA256)


def test_unverified_rotated_key_group_rejected():
    reject(lambda: validate_play_signer_groups({"generatedApks": [
        {"certificateSha256Hash": SHA256},
        {"certificateSha256Hash": "3" * 64},
    ]}, SHA256))


def test_missing_play_key_group_rejected():
    reject(lambda: validate_play_signer_groups({}, SHA256))

def test_current_apksigner_v3_signer():
    output = SIGNER.replace("Signer #1", "V3.0 Signer:")
    assert parse_verified_signer(output + "Source Stamp Signer: certificate SHA-1 digest: " + "3" * 40) == (SHA1, SHA256)


def test_distinct_v3_rotation_signers_rejected():
    reject(lambda: parse_verified_signer(SIGNER.replace("Signer #1", "V3.0 Signer:") + SIGNER.replace("Signer #1", "V3.1 Signer:")))


def test_rotation_selects_universal_and_base_master():
    other = "3" * 64
    data = {"generatedApks": [
        {"certificateSha256Hash": SHA256, "generatedUniversalApk": {"downloadId": "u"}},
        {"certificateSha256Hash": other, "generatedSplitApks": [
            {"moduleName": "base", "splitId": "config.en", "downloadId": "locale"},
            {"moduleName": "feature", "downloadId": "feature"},
            {"moduleName": "base", "splitId": "", "downloadId": "master"},
        ]},
    ]}
    assert select_signer_apks(data) == [(SHA256, "u"), (other, "master")]
    validate_play_signer_groups(data, {SHA256, other})
    reject(lambda: validate_play_signer_groups(data, {SHA256}))


def test_standalone_supported():
    data = {"generatedApks": [{
        "certificateSha256Hash": SHA256,
        "generatedStandaloneApks": [{"downloadId": "standalone"}],
    }]}
    assert select_signer_apks(data) == [(SHA256, "standalone")]


def test_rotation_rejects_missing_application_apk():
    data = {"generatedApks": [{
        "certificateSha256Hash": SHA256,
        "generatedSplitApks": [{"moduleName": "base", "splitId": "config.en", "downloadId": "locale"}],
        "generatedRecoveryModules": [{"downloadId": "recovery"}],
    }]}
    reject(lambda: select_signer_apks(data))


def test_rotation_rejects_duplicate_group_or_download():
    first = {"certificateSha256Hash": SHA256, "generatedUniversalApk": {"downloadId": "u"}}
    reject(lambda: select_signer_apks({"generatedApks": [first, first]}))
    second = {**first, "certificateSha256Hash": "3" * 64}
    reject(lambda: select_signer_apks({"generatedApks": [first, second]}))


def rotated_signer_output():
    old = SIGNER.replace("Signer #1", "V3.0 Signer: (minSdkVersion=24, maxSdkVersion=32)")
    new = SIGNER.replace("Signer #1", "V3.1 Signer: (minSdkVersion=33, maxSdkVersion=2147483647)")
    return old + new.replace(SHA1, "3" * 40).replace(SHA256, "4" * 64)


def test_actual_v31_rotation_format_extracts_both_certificates():
    assert parse_verified_signers(rotated_signer_output()) == {
        (SHA1, SHA256), ("3" * 40, "4" * 64),
    }


def test_rotated_signer_ranges_must_not_overlap_or_have_gaps():
    reject(lambda: parse_verified_signers(rotated_signer_output().replace("minSdkVersion=33", "minSdkVersion=32")))
    reject(lambda: parse_verified_signers(rotated_signer_output().replace("minSdkVersion=33", "minSdkVersion=34")))


def test_rotated_signer_must_have_both_digests():
    output = "\n".join(line for line in rotated_signer_output().splitlines()
                       if not ("V3.1" in line and "SHA-1" in line))
    reject(lambda: parse_verified_signers(output))


def test_unknown_signing_certificate_format_fails_closed():
    output = SIGNER + SIGNER.replace("Signer #1", "Future Signer")
    reject(lambda: parse_verified_signers(output))


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("PASS", name)
