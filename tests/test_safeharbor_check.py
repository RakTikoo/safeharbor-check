"""Tests for safeharbor-check.

All fixtures are synthetic (fake people, fake numbers) and built in
code. Run from the repo root:  python3 run_tests.py
"""

import csv
import io
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from safeharbor_check import core  # noqa: E402


def check(rows, fieldnames=None):
    fieldnames = fieldnames or list(rows[0].keys())
    return core.check_data(fieldnames, rows)


def statuses(result, letter=None, column=None):
    out = []
    for f in result.findings:
        if letter and f.letter != letter:
            continue
        if column and f.column != column:
            continue
        out.append(f.status)
    return out


def run_cli(*argv):
    env = dict(os.environ)
    env["PYTHONPATH"] = str(ROOT) + os.pathsep + env.get("PYTHONPATH", "")
    return subprocess.run(
        [sys.executable, "-m", "safeharbor_check", *argv],
        capture_output=True, text=True, cwd=ROOT, env=env)


def write_csv(path, fieldnames, rows):
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=fieldnames)
        w.writeheader()
        w.writerows(rows)


class DateRuleTests(unittest.TestCase):
    def test_precise_date_is_violation(self):
        r = check([{"admission_date": "2021-03-04"}])
        self.assertIn("VIOLATION", statuses(r, "C", "admission_date"))

    def test_us_date_is_violation(self):
        r = check([{"visit_date": "3/4/2021"}])
        self.assertIn("VIOLATION", statuses(r, "C", "visit_date"))

    def test_year_only_is_ok(self):
        r = check([{"admission_date": "2021"}, {"admission_date": "2019"}])
        self.assertEqual(statuses(r, "C", "admission_date"), ["OK"])


class AgeRuleTests(unittest.TestCase):
    def test_age_over_89_is_violation(self):
        r = check([{"age": "42"}, {"age": "95"}])
        self.assertIn("VIOLATION", statuses(r, "C", "age"))

    def test_age_90_plus_aggregate_is_ok(self):
        r = check([{"age": "42"}, {"age": "90+"}])
        self.assertEqual(statuses(r, "C", "age"), ["OK"])

    def test_age_exactly_89_is_ok_90_is_not(self):
        self.assertEqual(statuses(check([{"age": "89"}]), "C", "age"),
                         ["OK"])
        self.assertIn("VIOLATION",
                      statuses(check([{"age": "90"}]), "C", "age"))


class ZipRuleTests(unittest.TestCase):
    def test_zip5_is_violation(self):
        r = check([{"zip_code": "94110"}])
        self.assertIn("VIOLATION", statuses(r, "B", "zip_code"))

    def test_zip_plus4_is_violation(self):
        r = check([{"zip_code": "94110-1234"}])
        self.assertIn("VIOLATION", statuses(r, "B", "zip_code"))

    def test_restricted_zip3_is_violation(self):
        # 036 is one of the 17 HHS-published restricted prefixes.
        r = check([{"zip_code": "036"}])
        self.assertIn("VIOLATION", statuses(r, "B", "zip_code"))

    def test_unrestricted_zip3_is_not_passed_it_is_unverified(self):
        # 941 is not in the bundled list, but the list is from the
        # 2000 Census: the tool must NOT report this as verified OK.
        r = check([{"zip_code": "941"}])
        self.assertEqual(statuses(r, "B", "zip_code"), ["CANNOT_VERIFY"])
        self.assertEqual(r.exit_code, 3)

    def test_zip_000_is_ok(self):
        r = check([{"zip_code": "000"}])
        self.assertEqual(statuses(r, "B", "zip_code"), ["OK"])

    def test_bundled_zip_list_is_the_hhs_17(self):
        prefixes, src = core.load_restricted_zip3()
        self.assertEqual(len(prefixes), 17)
        for p in ("036", "059", "063", "102", "203", "556", "692", "790",
                  "821", "823", "830", "831", "878", "879", "884", "890",
                  "893"):
            self.assertIn(p, prefixes)
        self.assertIn("2012", src)


class PatternClassTests(unittest.TestCase):
    def test_ssn_pattern_flagged(self):
        r = check([{"study_code": "123-45-6789"}])
        self.assertIn("VIOLATION", statuses(r, "G"))

    def test_ssn_column_flagged(self):
        r = check([{"ssn": "123-45-6789"}])
        self.assertIn("VIOLATION", statuses(r, "G", "ssn"))

    def test_phone_column_and_pattern_flagged(self):
        r = check([{"phone_number": "555-123-4567"}])
        self.assertIn("VIOLATION", statuses(r, "D", "phone_number"))

    def test_phone_pattern_hiding_in_unlabelled_column(self):
        r = check([{"contact": "call 555-123-4567"}])
        self.assertIn("VIOLATION", statuses(r, "D", "contact"))

    def test_email_flagged(self):
        r = check([{"email_address": "fake.person@example.invalid"}])
        self.assertIn("VIOLATION", statuses(r, "F", "email_address"))

    def test_url_and_ip_flagged(self):
        r = check([{"website_url": "https://example.invalid/x"},
                   ])
        self.assertIn("VIOLATION", statuses(r, "N", "website_url"))
        r = check([{"ip_address": "192.0.2.10"}])
        self.assertIn("VIOLATION", statuses(r, "O", "ip_address"))


class NameOnlyClassTests(unittest.TestCase):
    def test_name_column_flagged(self):
        r = check([{"patient_name": "Fake Person"}])
        self.assertIn("VIOLATION", statuses(r, "A", "patient_name"))

    def test_mrn_column_flagged(self):
        r = check([{"mrn": "0001234567"}])
        self.assertIn("VIOLATION", statuses(r, "H", "mrn"))

    def test_address_and_city_flagged(self):
        r = check([{"street_address": "1 Fake Street", "city": "Faketown"}])
        self.assertIn("VIOLATION", statuses(r, "B", "street_address"))
        self.assertIn("VIOLATION", statuses(r, "B", "city"))

    def test_other_name_only_classes_flagged(self):
        cases = [
            ({"fax_number": "555-123-4567"}, "E"),
            ({"health_plan_id": "HP-998877"}, "I"),
            ({"account_number": "AC-112233"}, "J"),
            ({"license_number": "LIC-4455"}, "K"),
            ({"vehicle_vin": "1FAKEVIN00000000"}, "L"),
            ({"device_serial": "SN-778899"}, "M"),
            ({"fingerprint_id": "FP-001"}, "P"),
            ({"photo_file": "face1.jpg"}, "Q"),
        ]
        for row, letter in cases:
            with self.subTest(letter=letter):
                self.assertIn("VIOLATION", statuses(check([row]), letter))

    def test_state_column_is_not_flagged(self):
        r = check([{"state": "CA"}])
        self.assertNotIn("VIOLATION", statuses(r, column="state"))


class SpanishFrenchAliasTests(unittest.TestCase):
    ALIASES = {
        "A": ("nombre", "nombres", "apellido", "apellidos",
              "nombre_completo", "nom", "prenom", "nom_complet"),
        "B": ("direccion", "ciudad", "municipio", "provincia",
              "departamento", "codigo_postal", "adresse", "ville",
              "departement", "code_postal"),
        "C": ("fecha", "fecha_nacimiento", "fecha_de_nacimiento",
              "fecha_nac", "date_naissance", "date_de_naissance",
              "naissance"),
        "D": ("telefono", "celular", "movil", "tfno", "telefono_fijo",
              "numero_de_telefono"),
        "F": ("correo", "correo_electronico", "courriel",
              "courriel_electronique"),
        "G": ("seguro_social", "numero_de_seguro_social",
              "securite_sociale", "numero_de_securite_sociale"),
        "H": ("historia_clinica", "numero_de_historia",
              "numero_historia", "dossier_medical", "numero_de_dossier"),
        "I": ("afiliado", "numero_de_afiliado", "beneficiario",
              "numero_de_beneficiario", "beneficiaire",
              "numero_de_beneficiaire", "mutuelle"),
        "J": ("cuenta", "numero_de_cuenta", "compte", "numero_de_compte"),
        "K": ("licencia", "permiso", "certificado", "permis",
              "permis_de_conduire", "certificat"),
        "L": ("vehiculo", "matricula", "placa", "patente", "vehicule",
              "immatriculation", "plaque_immatriculation"),
        "M": ("dispositivo", "numero_de_serie", "appareil"),
        "N": ("sitio_web", "pagina_web", "site_web", "adresse_web"),
        "O": ("direccion_ip",),
        "P": ("huella", "huella_dactilar", "biometria", "empreinte",
              "empreinte_digitale", "biometrie"),
        "Q": ("foto", "fotografia", "imagen", "photographie"),
    }
    SAMPLES = {
        "A": "Fake Person",
        "B": "28001",
        "C": "1990-05-04",
        "D": "555-123-4567",
        "F": "fake.person@example.invalid",
        "G": "123-45-6789",
        "H": "MR-001",
        "I": "HP-001",
        "J": "AC-001",
        "K": "LIC-001",
        "L": "VIN-001",
        "M": "SN-001",
        "N": "https://example.invalid/x",
        "O": "192.0.2.10",
        "P": "FP-001",
        "Q": "face1.jpg",
    }

    def test_each_alias_maps_to_exactly_one_class(self):
        seen = {}
        for letter, hints in core.NAME_HINTS.items():
            for hint in hints:
                self.assertNotIn(hint, seen,
                                 f"{hint!r} in both {seen.get(hint)} and {letter}")
                seen[hint] = letter
        for letter, aliases in self.ALIASES.items():
            for alias in aliases:
                self.assertEqual(seen.get(alias), letter)

    def test_each_alias_flag_its_class(self):
        for letter, aliases in self.ALIASES.items():
            for alias in aliases:
                with self.subTest(alias=alias, letter=letter):
                    r = check([{alias: self.SAMPLES[letter]}])
                    self.assertIn("VIOLATION",
                                  statuses(r, letter, alias))
                    self.assertEqual(r.exit_code, 1)

    def test_aliases_map_to_the_same_class_as_the_english_column(self):
        pairs = [
            ("nombre", "patient_name", "A", "Fake Person"),
            ("fecha de nacimiento", "birth_date", "C", "1990-05-04"),
            ("dirección", "street_address", "B", "1 Fake Street"),
            ("código postal", "zip_code", "B", "28001"),
            ("correo electrónico", "email_address", "F",
             "fake.person@example.invalid"),
            ("número de cuenta", "account_number", "J", "AC-001"),
            ("numéro de compte", "account_number", "J", "AC-001"),
            ("prénom", "first_name", "A", "Fake"),
            ("code postal", "zip_code", "B", "75001"),
            ("numéro de sécurité sociale", "ssn", "G", "123-45-6789"),
            ("téléphone", "phone_number", "D", "555-123-4567"),
            ("numéro de dossier", "medical_record_number", "H", "MR-001"),
            ("immatriculation", "vehicle_plate", "L", "VIN-001"),
            ("photo", "photo_file", "Q", "face1.jpg"),
        ]
        for alias, english, letter, value in pairs:
            with self.subTest(alias=alias):
                r_alias = check([{alias: value}])
                r_english = check([{english: value}])
                self.assertIn("VIOLATION",
                              statuses(r_alias, letter, alias))
                self.assertIn("VIOLATION",
                              statuses(r_english, letter, english))

    def test_aliases_are_case_and_accent_insensitive(self):
        cases = [
            ({"Dirección": "Calle Falsa 1"}, "B"),
            ({"CÓDIGO POSTAL": "28001"}, "B"),
            ({"Fecha de Nacimiento": "1990-05-04"}, "C"),
            ({"Téléphone": "555-123-4567"}, "D"),
            ({"Numéro de Sécurité Sociale": "123-45-6789"}, "G"),
            ({"Prénom": "Fake"}, "A"),
            ({"Numéro de Dossier": "MR-001"}, "H"),
        ]
        for row, letter in cases:
            column = list(row)[0]
            with self.subTest(column=column):
                r = check([row])
                self.assertIn("VIOLATION", statuses(r, letter, column))

    def test_english_example_report_is_unchanged(self):
        fields, rows = core.read_csv(ROOT / "examples/patients_fake.csv")
        report = core.format_report(core.check_data(fields, rows),
                                    "examples/patients_fake.csv")
        self.assertEqual(
            report,
            (ROOT / "examples/patients_fake_report.txt").read_text(
                encoding="utf-8"))


class FreeTextTests(unittest.TestCase):
    def test_free_text_column_cannot_verify_never_passes(self):
        r = check([{"clinician_notes": "Seen today. Doing well."}])
        col_status = statuses(r, column="clinician_notes")
        self.assertEqual(col_status, ["CANNOT_VERIFY"])
        self.assertNotIn("OK", col_status)
        self.assertEqual(r.exit_code, 3)

    def test_free_text_with_identifier_inside_reports_both(self):
        r = check([{"notes": "Call the patient at 555-123-4567 soon."}])
        f = [x for x in r.findings if x.column == "notes"][0]
        self.assertEqual(f.status, "CANNOT_VERIFY")
        self.assertIn("ALSO FOUND", f.detail)

    def test_name_only_report_preserves_original_headers_in_order(self):
        result = check([{"First Name": "A", "LAST_NAME": "B", "age": "42"}])
        report = core.format_report(result, "x.csv")
        self.assertIn("matched columns: 'First Name', 'LAST_NAME'", report)
        self.assertEqual(report.count("matched columns:"), 1)

    def test_report_omits_empty_name_matches(self):
        report = core.format_report(check([{"age": "42"}]), "x.csv")
        self.assertNotIn("matched columns:", report)

    def test_report_always_carries_residual_risk_note(self):
        r = check([{"age": "42"}])
        report = core.format_report(r, "x.csv")
        self.assertIn("RESIDUAL RISK", report)
        self.assertIn("cannot be verified", report)
        self.assertIn("CANNOT VERIFY", report)
        self.assertIn("ZIP LIST LIMIT", report)
        # The report must never certify anything.
        self.assertIn("does not certify", report)


class CleanFileTests(unittest.TestCase):
    def test_clean_file_passes_mechanical_checks(self):
        rows = [
            {"study_id": "S-001", "birth_year": "1960", "age": "66",
             "state": "CA", "zip_code": "000", "sex": "F"},
            {"study_id": "S-002", "birth_year": "1985", "age": "41",
             "state": "VT", "zip_code": "000", "sex": "M"},
        ]
        r = check(rows)
        self.assertEqual(r.violations, [])
        self.assertEqual(r.unverified, [])
        self.assertEqual(r.exit_code, 0)
        report = core.format_report(r, "clean.csv")
        self.assertIn("NO MECHANICAL VIOLATIONS FOUND", report)
        # ... and even then the residual-risk note is present.
        self.assertIn("RESIDUAL RISK", report)


class ApplyTests(unittest.TestCase):
    def setUp(self):
        self.rows = [
            {"study_id": "S-001", "admission_date": "2021-03-04",
             "zip_code": "94110", "age": "95", "ssn": "123-45-6789",
             "site_label": "alpha, ward 3"},
            {"study_id": "S-002", "admission_date": "March 4, 2020",
             "zip_code": "03601", "age": "42", "ssn": "987-65-4321",
             "site_label": "beta, ward 1"},
        ]
        self.fields = list(self.rows[0].keys())

    def test_apply_transforms_declared_columns(self):
        out = core.apply_data(
            self.fields, self.rows, date_cols=("admission_date",),
            zip_cols=("zip_code",), age_cols=("age",), drop_cols=("ssn",))
        self.assertNotIn("ssn", out.fieldnames)
        self.assertEqual(out.rows[0]["admission_date"], "2021")
        self.assertEqual(out.rows[1]["admission_date"], "2020")
        self.assertEqual(out.rows[0]["zip_code"], "941")
        # 03601 -> prefix 036 is restricted -> 000
        self.assertEqual(out.rows[1]["zip_code"], "000")
        self.assertEqual(out.rows[0]["age"], "90+")
        self.assertEqual(out.rows[1]["age"], "42")

    def test_apply_never_touches_undeclared_columns(self):
        out = core.apply_data(
            self.fields, self.rows, date_cols=("admission_date",))
        for before, after in zip(self.rows, out.rows):
            self.assertEqual(after["zip_code"], before["zip_code"])
            self.assertEqual(after["age"], before["age"])
            self.assertEqual(after["ssn"], before["ssn"])
            self.assertEqual(after["site_label"], before["site_label"])
            self.assertEqual(after["study_id"], before["study_id"])

    def test_apply_with_no_declarations_refuses(self):
        with self.assertRaises(core.SafeHarborError):
            core.apply_data(self.fields, self.rows)

    def test_apply_unknown_declared_column_refuses(self):
        with self.assertRaises(core.SafeHarborError):
            core.apply_data(self.fields, self.rows, date_cols=("nope",))

    def test_apply_unreadable_date_refuses_cleanly(self):
        rows = [{"d": "sometime last spring"}]
        with self.assertRaises(core.SafeHarborError):
            core.apply_data(["d"], rows, date_cols=("d",))

    def test_apply_unreadable_zip_refuses_cleanly(self):
        rows = [{"z": "not-a-zip"}]
        with self.assertRaises(core.SafeHarborError):
            core.apply_data(["z"], rows, zip_cols=("z",))

    def test_apply_log_carries_warnings(self):
        out = core.apply_data(
            self.fields, self.rows, zip_cols=("zip_code",))
        log = "\n".join(out.log_lines)
        self.assertIn("ZIP LIST LIMIT", log)
        self.assertIn("RESIDUAL RISK", log)
        self.assertIn("does not certify", log)


class AdversarialReviewTests(unittest.TestCase):
    """Regression tests added by the independent adversarial review."""

    def test_unlabelled_date_formats_flagged(self):
        for value in ("2021/03/04", "2021-03-04T10:00:00", "4 Mar 2021",
                      "March 2021", "2021-03", "20210304", "03.04.2021"):
            with self.subTest(value=value):
                r = check([{"field_x": value}])
                self.assertIn("VIOLATION", statuses(r, "C", "field_x"))

    def test_ipv6_in_unlabelled_column_flagged(self):
        r = check([{"code": "2001:db8::1"}])
        self.assertIn("VIOLATION", statuses(r, "O", "code"))

    def test_ipv6_in_labelled_ip_column_flagged_by_value(self):
        r = check([{"ip_address": "2001:db8::1"}])
        self.assertIn("VIOLATION", statuses(r, "O", "ip_address"))

    def test_time_value_is_not_an_ip(self):
        r = check([{"code": "10:20:30"}])
        self.assertNotIn("VIOLATION", statuses(r, column="code"))

    def test_more_free_text_headers_cannot_verify(self):
        for col in ("summary", "observations", "details", "history",
                    "visit_reason"):
            with self.subTest(col=col):
                r = check([{col: "Patient doing well, follow up soon."}])
                self.assertEqual(statuses(r, column=col),
                                 ["CANNOT_VERIFY"])

    def test_years_old_is_an_age_column(self):
        r = check([{"years_old": "95"}])
        self.assertIn("VIOLATION", statuses(r, "C", "years_old"))
        r = check([{"years_old": "50"}])
        self.assertEqual(statuses(r, "C", "years_old"), ["OK"])

    def test_birth_year_indicating_age_over_89_is_violation(self):
        r = check([{"birth_year": "1900"}])
        self.assertIn("VIOLATION", statuses(r, "C", "birth_year"))
        r = check([{"birth_year": "1960"}])
        self.assertEqual(statuses(r, "C", "birth_year"), ["OK"])
        # A non-birth date column keeps the plain year rule.
        r = check([{"admission_date": "1900"}])
        self.assertEqual(statuses(r, "C", "admission_date"), ["OK"])

    def test_age_aggregate_with_space_is_ok(self):
        r = check([{"age": "90 +"}])
        self.assertEqual(statuses(r, "C", "age"), ["OK"])

    def test_apply_age_aggregate_with_space(self):
        out = core.apply_data(["a"], [{"a": "90 +"}], age_cols=("a",))
        self.assertEqual(out.rows[0]["a"], "90+")

    def test_apply_month_year_and_year_month_dates(self):
        for value in ("March 2021", "2021-03", "03.04.2021"):
            with self.subTest(value=value):
                out = core.apply_data(["d"], [{"d": value}],
                                      date_cols=("d",))
                self.assertEqual(out.rows[0]["d"], "2021")

    def test_duplicate_headers_are_a_clean_error(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "dup.csv"
            p.write_text("a,a\n1,2\n", encoding="utf-8")
            with self.assertRaises(core.SafeHarborError):
                core.read_csv(p)


class CliTests(unittest.TestCase):
    def test_cli_check_dirty_and_clean(self):
        with tempfile.TemporaryDirectory() as td:
            dirty = Path(td) / "dirty.csv"
            write_csv(dirty, ["patient_name", "age"],
                      [{"patient_name": "Fake Person", "age": "95"}])
            proc = run_cli("check", str(dirty))
            self.assertEqual(proc.returncode, 1)
            self.assertIn("(A) Names", proc.stdout)
            self.assertIn("(R)", proc.stdout)
            self.assertIn("RESIDUAL RISK", proc.stdout)

            clean = Path(td) / "clean.csv"
            write_csv(clean, ["birth_year", "age", "zip_code"],
                      [{"birth_year": "1960", "age": "66",
                        "zip_code": "000"}])
            proc = run_cli("check", str(clean))
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

    def test_cli_apply_end_to_end(self):
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "in.csv"
            write_csv(src, ["admission_date", "zip_code", "age", "keep_me"],
                      [{"admission_date": "2021-03-04", "zip_code": "03601",
                        "age": "95", "keep_me": "2021-03-04"}])
            out = Path(td) / "out.csv"
            proc = run_cli("apply", str(src), "--out", str(out),
                           "--dates", "admission_date", "--zips", "zip_code",
                           "--ages", "age")
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            text = out.read_text(encoding="utf-8")
            self.assertIn("2021,000,90+,2021-03-04", text)
            self.assertTrue(Path(str(out) + ".log.txt").is_file())

    def test_cli_missing_file_is_clean_error(self):
        proc = run_cli("check", "/nonexistent/nope.csv")
        self.assertEqual(proc.returncode, 2)
        self.assertIn("error:", proc.stderr)
        self.assertNotIn("Traceback", proc.stderr)


class DelimiterTests(unittest.TestCase):
    def test_check_tsv_matches_csv(self):
        fields, rows = core.read_csv(ROOT / "examples/patients_fake.csv")
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "patients.tsv"
            core.write_csv(src, fields, rows, delimiter="\t")
            for delimiter in ("\t", r"\t"):
                with self.subTest(delimiter=delimiter):
                    proc = run_cli("check", str(src), "--delimiter", delimiter)
                    expected = core.format_report(core.check_data(fields, rows), str(src))
                    self.assertEqual(proc.returncode, 1, proc.stderr)
                    self.assertIn("delimiter    : '\\t'\n", proc.stdout)
                    self.assertEqual(proc.stdout.replace("delimiter    : '\\t'\n", ""), expected)

    def test_apply_uses_declared_delimiter_for_reading_and_writing(self):
        with tempfile.TemporaryDirectory() as td:
            for argument in ("\t", r"\t", ";", "|", "\u00a7"):
                delimiter = "\t" if argument == r"\t" else argument
                with self.subTest(delimiter=argument):
                    src, out = Path(td) / "input.txt", Path(td) / "output.txt"
                    rows = [{"admission_date": "2021-03-04", "keep": f"a{delimiter}b"}]
                    core.write_csv(src, list(rows[0]), rows, delimiter=delimiter)
                    proc = run_cli("apply", str(src), "--out", str(out),
                                   "--dates", "admission_date", "--delimiter", argument)
                    self.assertEqual(proc.returncode, 0, proc.stderr)
                    fields, actual = core.read_csv(out, delimiter=delimiter)
                    self.assertEqual(fields, list(rows[0]))
                    self.assertEqual(actual, [{"admission_date": "2021", "keep": f"a{delimiter}b"}])
                    log = Path(str(out) + ".log.txt").read_text(encoding="utf-8")
                    self.assertIn(f"delimiter    : {delimiter!a}\n", log)

    def test_invalid_delimiters_are_one_line_errors(self):
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "output.csv"
            for command in ("check", "apply"):
                # NUL cannot be passed as an OS argument; test it in core below.
                for delimiter in ("", ";;", "\\n", "\n", "\r"):
                    with self.subTest(command=command, delimiter=delimiter):
                        args = [command, str(ROOT / "examples/patients_fake.csv")]
                        if command == "apply":
                            args += ["--out", str(out), "--dates", "admission_date"]
                        proc = run_cli(*args, "--delimiter", delimiter)
                        self.assertEqual(proc.returncode, 2)
                        self.assertEqual(proc.stdout, "")
                        self.assertEqual(len(proc.stderr.splitlines()), 1)
                        self.assertTrue(proc.stderr.startswith("error:"))
                        self.assertFalse(out.exists())

    def test_core_invalid_delimiter_does_not_create_output(self):
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "output.csv"
            for delimiter in ("", ";;", "\n", "\r", "\0", None):
                with self.subTest(delimiter=delimiter):
                    with self.assertRaises(core.SafeHarborError):
                        core.write_csv(out, ["age"], [{"age": "40"}], delimiter=delimiter)
                    self.assertFalse(out.exists())

    def test_explicit_comma_reports_delimiter_but_default_does_not(self):
        src = str(ROOT / "examples/patients_fake.csv")
        default = run_cli("check", src)
        explicit = run_cli("check", src, "--delimiter", ",")
        self.assertEqual(explicit.returncode, default.returncode)
        self.assertNotIn("delimiter    :", default.stdout)
        self.assertEqual(explicit.stdout.replace("delimiter    : ','\n", ""), default.stdout)

    def test_skill_copies_are_identical(self):
        expected = (ROOT / "SKILL.md").read_bytes()
        for folder in (".agents", ".claude"):
            self.assertEqual((ROOT / folder / "skills/safeharbor-check/SKILL.md").read_bytes(), expected)

    def test_default_demos_match_existing_fixtures(self):
        fields, rows = core.read_csv(ROOT / "examples/patients_fake.csv")
        report = core.format_report(core.check_data(fields, rows), "examples/patients_fake.csv")
        self.assertEqual(report, (ROOT / "examples/patients_fake_report.txt").read_text(encoding="utf-8"))
        result = core.apply_data(
            fields, rows, date_cols=("admission_date",), zip_cols=("zip_code",),
            age_cols=("age",), drop_cols=("patient_name", "phone_number", "clinician_notes"))
        self.assertEqual("\n".join(result.log_lines) + "\n",
                         (ROOT / "examples/patients_fake_transform.log.txt").read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "output.csv"
            core.write_csv(out, result.fieldnames, result.rows)
            self.assertEqual(out.read_text(encoding="utf-8"),
                             (ROOT / "examples/patients_fake_transformed.csv").read_text(encoding="utf-8"))

    def test_saved_report_includes_declared_delimiter(self):
        with tempfile.TemporaryDirectory() as td:
            report = Path(td) / "report.txt"
            proc = run_cli("check", str(ROOT / "examples/patients_fake.csv"),
                           "--delimiter", ",", "--report", str(report))
            self.assertEqual(proc.returncode, 1)
            self.assertEqual(report.read_text(encoding="utf-8"), proc.stdout)
            self.assertIn("delimiter    : ','\n", proc.stdout)

    def test_tsv_example_matches_csv_example(self):
        # run_cli uses the repo root as cwd, so relative paths appear in
        # the report header exactly as the stored demo does.
        csv_proc = run_cli("check", "examples/patients_fake.csv")
        tsv_proc = run_cli("check", "examples/patients_fake.tsv", "--delimiter", r"\t")

        # Same verdict and exit code as the comma demo.
        self.assertEqual(csv_proc.returncode, 1, csv_proc.stderr)
        self.assertEqual(tsv_proc.returncode, csv_proc.returncode, tsv_proc.stderr)
        self.assertIn("violations found        : 5", tsv_proc.stdout)

        # The per-class results are identical; only the two header lines
        # (file name and declared delimiter) differ.
        def body(text):
            return "\n".join(
                line for line in text.splitlines()
                if not line.startswith("file checked :")
                and not line.startswith("delimiter    :"))

        self.assertEqual(body(tsv_proc.stdout), body(csv_proc.stdout))

        # The stored TSV report is the real output, byte for byte.
        self.assertEqual(
            tsv_proc.stdout,
            (ROOT / "examples/patients_fake_tsv_report.txt").read_text(encoding="utf-8"))

    def test_read_csv_does_not_guess_tabs(self):
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "input.tsv"
            src.write_text("age\tstate\n40\tCA\n", encoding="utf-8")
            fields, _ = core.read_csv(src)
            self.assertEqual(fields, ["age\tstate"])
            fields, _ = core.read_csv(src, delimiter="\t")
            self.assertEqual(fields, ["age", "state"])


class Zip3ListOptionTests(unittest.TestCase):
    def _list(self, td, prefixes, name="custom_zip3.csv"):
        path = Path(td) / name
        path.write_text("zip3\n" + "\n".join(prefixes) + "\n",
                        encoding="utf-8")
        return path

    def test_custom_list_flags_prefix_bundled_does_not(self):
        with tempfile.TemporaryDirectory() as td:
            path = self._list(td, ["941"])
            custom = core.load_custom_zip3(path)
            r = check([{"zip_code": "941"}])
            r_custom = core.check_data(["zip_code"], [{"zip_code": "941"}],
                                       zip_list=custom)
            self.assertEqual(statuses(r, "B", "zip_code"), ["CANNOT_VERIFY"])
            self.assertEqual(statuses(r_custom, "B", "zip_code"),
                             ["VIOLATION"])
            self.assertIn("custom restricted list (custom_zip3.csv)",
                          [f.detail for f in r_custom.findings
                           if f.letter == "B"][0])

    def test_custom_list_does_not_flag_prefix_only_in_bundled(self):
        with tempfile.TemporaryDirectory() as td:
            path = self._list(td, ["941"])
            custom = core.load_custom_zip3(path)
            r_bundled = check([{"zip_code": "036"}])
            r_custom = core.check_data(["zip_code"], [{"zip_code": "036"}],
                                       zip_list=custom)
            self.assertEqual(statuses(r_bundled, "B", "zip_code"),
                             ["VIOLATION"])
            self.assertEqual(statuses(r_custom, "B", "zip_code"),
                             ["CANNOT_VERIFY"])
            detail = [f.detail for f in r_custom.findings
                      if f.letter == "B"][0]
            self.assertIn("not flagged by the list used", detail)
            self.assertIn("not verified against current Census data", detail)

    def test_custom_list_accepts_bundled_file_shape(self):
        custom = core.load_custom_zip3(
            ROOT / "safeharbor_check/data/zip3_restricted_hhs.csv")
        self.assertTrue(custom.custom)
        self.assertEqual(len(custom.prefixes), 17)
        self.assertIn("036", custom.prefixes)

    def test_custom_list_report_names_file_and_prefix_count(self):
        with tempfile.TemporaryDirectory() as td:
            path = self._list(td, ["941", "942"])
            custom = core.load_custom_zip3(path)
            r = core.check_data(["zip_code"], [{"zip_code": "941"}],
                                zip_list=custom)
            report = core.format_report(r, "x.csv", zip_list=custom)
            self.assertIn("user-supplied file custom_zip3.csv (2 prefixes)",
                          report)
            self.assertIn("Custom restricted ZIP prefixes: 2 "
                          "(user-supplied list custom_zip3.csv).", report)
            self.assertIn("'not flagged by the list used -- not verified "
                          "against current Census data'", report)
            self.assertIn("never as verified safe", report)
            self.assertNotIn("Bundled restricted ZIP prefixes", report)
            self.assertNotIn("in the bundled restricted list", report)
            # Without the option the bundled wording is unchanged.
            default_report = core.format_report(
                core.check_data(["zip_code"], [{"zip_code": "941"}]), "x.csv")
            self.assertIn("Bundled restricted ZIP prefixes: 17", default_report)
            self.assertIn("ZIP LIST LIMIT: the bundled restricted-prefix", default_report)

    def test_custom_list_apply_log_names_file_and_prefix_count(self):
        with tempfile.TemporaryDirectory() as td:
            path = self._list(td, ["941"])
            custom = core.load_custom_zip3(path)
            rows = [{"zip_code": "94110"}, {"zip_code": "03601"},
                    {"zip_code": "941"}]
            out = core.apply_data(["zip_code"], rows, zip_cols=("zip_code",),
                                  zip_list=custom)
            self.assertEqual([r["zip_code"] for r in out.rows],
                             ["000", "036", "000"])
            log = "\n".join(out.log_lines)
            self.assertIn("user-supplied file custom_zip3.csv (1 prefix)",
                          log)
            self.assertIn("Custom restricted ZIP prefixes: 1 "
                          "(user-supplied list custom_zip3.csv).", log)
            self.assertIn("custom restricted list", log)
            self.assertNotIn("ZIP LIST LIMIT: the bundled", log)
            # Default behaviour is untouched.
            base = core.apply_data(["zip_code"], rows, zip_cols=("zip_code",))
            self.assertEqual([r["zip_code"] for r in base.rows],
                             ["941", "000", "941"])
            self.assertIn("Bundled restricted ZIP prefixes: 17",
                          "\n".join(base.log_lines))

    def test_custom_list_cli_check_and_apply(self):
        with tempfile.TemporaryDirectory() as td:
            path = self._list(td, ["941", "942"], name="revised.csv")
            src = Path(td) / "in.csv"
            write_csv(src, ["zip_code"], [{"zip_code": "941"}])
            proc = run_cli("check", str(src), "--zip3-list", str(path))
            self.assertEqual(proc.returncode, 1, proc.stderr)
            self.assertIn("Custom restricted ZIP prefixes: 2 "
                          "(user-supplied list revised.csv).", proc.stdout)
            self.assertIn("custom restricted list (revised.csv)",
                          proc.stdout)

            src2 = Path(td) / "in2.csv"
            write_csv(src2, ["zip_code"], [{"zip_code": "94110"}])
            out = Path(td) / "out.csv"
            proc = run_cli("apply", str(src2), "--out", str(out),
                           "--zips", "zip_code", "--zip3-list", str(path))
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn("000", out.read_text(encoding="utf-8"))
            log = Path(str(out) + ".log.txt").read_text(encoding="utf-8")
            self.assertIn("user-supplied list revised.csv", log)
            self.assertIn("Custom restricted ZIP prefixes: 2", log)

    def test_custom_list_missing_file_is_clean_error(self):
        with tempfile.TemporaryDirectory() as td:
            proc = run_cli("check", str(ROOT / "examples/patients_fake.csv"),
                           "--zip3-list", str(Path(td) / "nope.csv"))
            self.assertEqual(proc.returncode, 2)
            self.assertEqual(proc.stdout, "")
            self.assertEqual(len(proc.stderr.splitlines()), 1)
            self.assertTrue(proc.stderr.startswith("error:"))
            self.assertNotIn("Traceback", proc.stderr)

    def test_custom_list_malformed_file_is_clean_error(self):
        with tempfile.TemporaryDirectory() as td:
            for body in ("zip3\n036\nalpha\n", "zip3\n1234\n",
                         "zip3\n", "# only comments\n"):
                with self.subTest(body=body):
                    path = Path(td) / "bad.csv"
                    path.write_text(body, encoding="utf-8")
                    with self.assertRaises(core.SafeHarborError):
                        core.load_custom_zip3(path)
                    proc = run_cli(
                        "check", str(ROOT / "examples/patients_fake.csv"),
                        "--zip3-list", str(path))
                    self.assertEqual(proc.returncode, 2)
                    self.assertEqual(len(proc.stderr.splitlines()), 1)
                    self.assertTrue(proc.stderr.startswith("error:"))
                    self.assertNotIn("Traceback", proc.stderr)

    def test_custom_list_error_in_apply_writes_no_output(self):
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "in.csv"
            write_csv(src, ["zip_code"], [{"zip_code": "94110"}])
            bad = Path(td) / "bad.csv"
            bad.write_text("zip3\nalpha\n", encoding="utf-8")
            out = Path(td) / "out.csv"
            proc = run_cli("apply", str(src), "--out", str(out),
                           "--zips", "zip_code", "--zip3-list", str(bad))
            self.assertEqual(proc.returncode, 2)
            self.assertFalse(out.exists())


if __name__ == "__main__":
    unittest.main()
