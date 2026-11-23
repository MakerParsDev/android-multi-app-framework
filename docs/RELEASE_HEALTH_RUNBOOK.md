# Release Health Runbook

Bu runbook her Android flavor release'i icin `+24`, `+48` ve `+72` saat saglik kontrolunu tanimlar. Release kimligi asagidaki tuple ile takip edilir:

```text
package_name + flavor + version_code + version_name + release_revision + release_track
```

Esiklerin makine tarafindan okunan kaynagi `config/runtime-observability-policy.json` dosyasidir. Bu dokuman ile policy celisirse policy gecerlidir.

## Kaynak otoritesi

| Sinyal | Kaynak otoritesi | Kullanim |
|---|---|---|
| Crash ve ANR rate | Google Play Vitals | Rollout durdurma, hotfix ve rollback karari |
| Fatal stack trace ve non-fatal | Firebase Crashlytics | Kok neden, flavor/version/revision ayrimi |
| Consent ve urun funnel eventleri | GA4 | UMP, ads ve urun davranisi |
| Request, match, show, impression ve gelir | AdMob | Ad delivery ve monetization sagligi |
| Release surumu ve track | Git revision + Play track + app version | Her sinyali dogru release ile eslestirme |

Sentry bu repository'nin kaynak otoritesi degildir. Yeni telemetry saglayicisi eklenirse ayni sinyal icin cift alarm uretmemeli ve bu tablo guncellenmelidir.

## Runtime sinyal sozlesmesi

Crashlytics her process icin su custom key'leri tasir:

- `package_name`
- `flavor`
- `version_code`
- `version_name`
- `build_type`
- `release_revision`
- `release_track`

Asagidaki operasyonel failure gruplari ayri exception siniflariyla kaydedilir:

- `billing_purchase_verification_failure`
- `remote_config_fetch_failure`
- `ump_consent_failure`
- `mobile_ads_initialization_failure`

Push registration failure'lari mevcut Crashlytics non-fatal akisini kullanir. Ad load/show failure'lari GA4'te placement, format, route, error code ve backoff attempt ile kaydedilir. `AdMob error code 3` no-fill'dir; `ad_technical_failure_rate` hesabina dahil edilmez.

Token, authorization header, e-posta veya kullanici kimligi runtime attribute olarak kaydedilmez.

## Checkpoint hazirligi

Release baslamadan once:

1. Git revision, flavor, version code/name ve Play track'i release kaydina yazin.
2. `config/runtime-health-snapshot.example.json` dosyasini kopyalayin.
3. Dosyadaki butun kimlik alanlarini release ile degistirin.
4. Ilgili checkpoint icin sekiz metrigin tamamini gercek verilerle doldurun. Ornek dosyadaki `synthetic: true` degerini sadece gercek olcumlere dayali snapshot icin kaldirin.
5. Her metrik icin ayni release versionCode'una ait `metric_evidence` kaydi ekleyin: policy'deki `source`, yetkili rapor tanimlayicisi `source_ref`, `version_code` ve ISO `start_date` / `end_date`. Icerik gizliyse sadece erisim kontrollu kayit tanimlayicisi kullanin.
6. Play Vitals crash/ANR icin `sample_size` olarak o surumun olculmus distinctUsers degerini; yeni issue sayisinda `sample_size`, farkli issue'lar arasinda tekrarsiz `affected_users` ve `deduplicated: true` kullanin. Diger bes oran icin gercek `numerator`, sifirdan buyuk `denominator`, ayni cohort'un uzlastigini bildiren `paired: true` ekleyin. `ad_technical_failure_rate` icin ayrica `no_fill_excluded: true` zorunludur. Hesaplanan oran, metrik degeri ile uyusmalidir.
7. Snapshot'i yalniz yetkili operasyonel depolamada tutun; secret, hesap tanimlayicisi veya hassas olay verisi repository'ye commit edilmez. Mevcut repository'de otomatik release-health toplama/yayinlama workflow'u yoktur.

Yerel degerlendirme:

```bash
python3 scripts/ci/validate_runtime_observability.py
python3 scripts/ci/evaluate_release_health.py \
  --snapshot /secure/path/release-health-snapshot.json \
  --expected-checkpoint 24 \
  --fail-on hotfix
```

### Kanitli snapshot formati

Asagidaki temsili alanlar, `metrics` altinda bildirilmis oranlari destekler; ornek sayilar ve kaynaklar gercek olcum yerine gecmez:

```json
"metric_evidence": {
  "crash_rate": {
    "source": "play_vitals",
    "source_ref": "authorized-release-scoped-report-id",
    "version_code": 53,
    "start_date": "2026-11-20",
    "end_date": "2026-11-21",
    "sample_size": 100
  },
  "push_registration_failure_rate": {
    "source": "ga4_and_firebase_crashlytics",
    "source_ref": "authorized-matched-cohort-report-id",
    "version_code": 53,
    "start_date": "2026-11-20",
    "end_date": "2026-11-21",
    "numerator": 2,
    "denominator": 100,
    "paired": true
  }
}
```

Ayni `metric_evidence` yapisi toplam sekiz metrik icin gereklidir.
Tek basina sayisal oran veya `0` artik bir release-health kabul kaniti degildir.
Eksik, baska versionCode'una ait, birbiriyle uyusmayan veya yanlis kaynaktan
alinan metrikler `INCOMPLETE` sonucunu uretir. Kanit alanlarindaki
`paired`, `deduplicated` ve `no_fill_excluded` beyanlarini gercek
raporlari kontrol etmeden `true` yazmayin. Bu alanlar kanit tutarliligini
zorunlu kilar; harici kaynaklari kendiliginden dogrulamaz.

Repository'deki `config/runtime-health-snapshot.example.json` **sentetiktir**:
`synthetic: true` oldugu icin evaluator bilerek `INCOMPLETE` (exit 2)
doner. CI'daki `evaluateRuntimeHealthExample` gorevi sadece ornegin
yanlislikla `HEALTHY` sonucuna donusmedigini onaylamak icin
`--expect-incomplete` kullanir; gercek release kontrolunde bu bayragi
**kullanmayin**.

`--expected-checkpoint` degerini planlanan kontrol saatine (24, 48 veya 72) ayarlayin.
Evaluator JSON ve Markdown raporlarini varsayilan olarak
`build/reports/release-health/decision.json` ve `decision.md` dosyalarina yazar.
`--output-dir` ile bu yolu degistirebilirsiniz. Sonucu release kaydina
yetkili erisimle ilistirin; GitHub Actions'in otomatik bir checkpoint/publish
workflow'u calistirdigini varsaymayin. `incomplete` karari exit code 2,
`--fail-on` esigi asimi exit code 1 uretir.

## Release-matched attempt/outcome telemetry (new signed builds)

Each actual operation emits a separate GA4 start event and exactly one terminal
outcome when it returns. These are low-cardinality event names with **no**
account, token, purchase, device or free-text error parameters.

| Operation | Attempt | Success | Failure |
| --- | --- | --- | --- |
| Server purchase verification | `billing_verification_attempt` | `billing_verification_success` | `billing_verification_failure` |
| Push registration sync | `push_registration_attempt` | `push_registration_success` | `push_registration_failure` |
| Remote Config fetch and activate | `remote_config_fetch_attempt` | `remote_config_fetch_success` | `remote_config_fetch_failure` |

Filter by the **same GA4 stream, signed app version and reporting date window**.
Compute a failure rate only when `attempts > 0` and the matching
`attempts == successes + failures` holds (allow for normal GA4 ingestion
latency before checking). Unfinished/cancelled work, consent-related data
omissions and mismatches mean **INCOMPLETE**, never a fabricated zero.
A completed retry is a *new attempt*; a scheduled retry that has not run is not.
Remote Config's `activated=false` is a successful fetch, not an error.
Billing counts purchase-verification attempts, never product catalogue reads,
checkout launches or other revenue events.

The new events cannot backfill denominators for Amen production v61.
For UMP, use the existing `consent_flow_started` and `consent_error`
events split by `consent_trigger`; old signed v61 does not emit runtime
attempts. GA4 and AdMob count different ad request populations until proved
otherwise. Technical ad error rates must exclude ordinary code-3 no-fill.
No extra SDK, analytics identifier, new provider or paid service is required.

## Metrik tanimlari

| Metrik | Hesap |
|---|---|
| `crash_rate` | Play Vitals user-perceived crash rate |
| `anr_rate` | Play Vitals user-perceived ANR rate |
| `new_error_affected_users` | Bu versionCode'da yeni crash/ANR issue'larindan etkilenen benzersiz kullanici |
| `billing_verification_failure_rate` | Basarisiz server verification / toplam verification attempt |
| `ad_technical_failure_rate` | Error code 3 haric teknik ad-load failure / toplam ad request |
| `ump_consent_failure_rate` | Aynı uygulama/sürüm/tetikleyici için ölçülen UMP `consent_error` / karşılık gelen `consent_flow_started` girişimi; eski veya eşleşmeyen olaylarda `INCOMPLETE` |
| `push_registration_failure_rate` | Final registration failure / registration sync attempt |
| `remote_config_failure_rate` | Fetch-and-activate failure / fetch-and-activate attempt |

Payda sifirsa metrigi `0` olarak uydurmayin. Snapshot'i eksik birakin; evaluator `INCOMPLETE` karari vererek rollout ilerlemesini engeller.

UMP icin `consent_error` olaylari `cold_start`, `runtime`, `debug_menu` ve
`privacy_options` gibi farkli asamalardan gelebilir. Bu asamalarin UMP
`requestConsentInfoUpdate` ve form gosterimi tek bir kullanici oturumuna
tekabül etmeyebilir. Oran icin pay ve paydayi **ayni uygulama, imzali
surum, tarih penceresi ve `consent_trigger`** temelinde uzlastirin;
GA4 olay sayilarini benzersiz kullanici veya SDK istek sayisi diye
yorumlamayin. `refreshConsent` ve zorunlu gizlilik formu icin
`consent_flow_started` sinyali bu degisiklikten sonra uretilir; eski
imzali surumlerdeki eksik baslangic olaylari geriye donuk tamamlanamaz.
Consent kaynakli GA4 olaylarinin iletilmemesi veya cift sayimi
dislanamiyorsa yine `INCOMPLETE` karari verin.

## +24 saat kontrolu

- Play Vitals'ta versionCode + device/API kiriliminda crash ve ANR rate'i alin.
- Yeni grouped error issue'larini etkilenen kullanici sayisina gore siralayin.
- Crashlytics'te ayni versionCode, flavor ve revision icin fatal/non-fatal gruplari kontrol edin.
- Billing, UMP, push ve Remote Config failure oranlarini hesaplayin.
- AdMob/GA4 ad request ve technical failure oranlarini placement bazinda kontrol edin.
- Remote Config degisikligi release ile ayni zaman araligindaysa once/sonra karsilastirmasi ekleyin.
- Evaluator sonucunu issue/release kaydina ilistirin.

## +48 saat kontrolu

- +24 saat bulgularinin kapanip kapanmadigini dogrulayin.
- Yeni device/API cluster veya artan affected-user trendi arayin.
- Ad match/show/eCPM ve teknik failure trendini onceki release ile karsilastirin.
- `WATCH` sinyallerinin owner ve aksiyon kaydi yoksa rollout ilerletmeyin.

## +72 saat kontrolu

- Crash/ANR, billing, consent, push ve Remote Config sinyallerinin stabil oldugunu dogrulayin.
- Acik grouped error issue'larini backlog veya incident olarak siniflandirin.
- Release'i `healthy`, `accepted-risk` veya `incident-follow-up` olarak kapatin.
- Threshold degisikligi gerekiyorsa ayni PR'da policy, gerekce ve testleri guncelleyin.

## Play grouped error triage

1. Issue'nun yalniz yeni versionCode'da mi goruldugunu kontrol edin.
2. User-perceived, affected users, report count, son gorulme zamani, API level ve device model kirilimini kaydedin.
3. Stack trace'i Crashlytics issue'su ve release revision ile eslestirin.
4. Reproduction durumu bilinmiyorsa owner atayin ve `WATCH` kabul suresi icinde yeniden kontrol edin.
5. Ayni stack yeni release ile basladiysa regression olarak isaretleyin.
6. Fix dogrulamasi icin issue ID, duzeltme commit'i ve hedef versionCode'u birbirine baglayin.

## Karar proseduru

Evaluator en yuksek esik ihlalini secer:

- `HEALTHY`: Rollout devam eder; sonraki checkpoint zorunludur.
- `WATCH`: Owner atanir, release notuna kayit dusulur ve policy'deki acknowledgement suresi icinde yeniden olculur.
- `HOTFIX`: Rollout pause edilir; P0/P1 incident acilir; duzeltme build'i hazirlanir ve ayni health gate'ten gecirilir.
- `ROLLBACK`: Play rollout halt/rollback edilir ve son Remote Config degisikligi geri alinir. Etkilenen release icin postmortem zorunludur.
- `INCOMPLETE`: Eksik metrik tamamlanmadan rollout artirilmaz.

Tek bir yeni P0 crash/ANR cluster'i, kullanici kaybi veya odeme dogrulama guvenligi problemi yuzdesel esik altinda kalsa bile manuel olarak `HOTFIX` ya da `ROLLBACK` seviyesine yukselebilir.

## Incident kapanisi

Incident kaydinda en az sunlar bulunmalidir:

- release identity tuple
- ilk alarm ve acknowledgement zamani
- kaynak dashboard/report baglantilari
- etkilenen flavor, versionCode, API/device segmenti
- karar ve karar sahibi
- rollback/hotfix commit ve yeni versionCode
- +24/+48/+72 dogrulama sonuclari
- kalici onleyici aksiyon
