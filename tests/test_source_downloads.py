from http.client import IncompleteRead
import io
import os
from pathlib import Path
import ssl
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError

from h2res_input_gui import missing_source_tokens
from power.demand import generate_electricity_demand_standalone as demand
import source_downloads
from transport.script import generate_transport_inputs_standalone as transport


class SourceDownloadTests(unittest.TestCase):
    def test_supplemental_ca_keeps_default_verification(self):
        with patch.dict(os.environ, {"H2RES_CA_BUNDLE": "network-ca.pem"}), \
             patch.object(source_downloads.ssl, "create_default_context") as default:
            self.assertIs(source_downloads.verified_tls_context(), default.return_value)
        default.return_value.load_verify_locations.assert_called_once_with(cafile="network-ca.pem")
        context = ssl.create_default_context()
        self.assertTrue(context.check_hostname)
        self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)

    def test_entsoe_tls_failure_names_cache_and_omits_token(self):
        error = URLError(ssl.SSLCertVerificationError("self-signed certificate in certificate chain"))
        with TemporaryDirectory() as folder, \
             patch.object(source_downloads, "urlopen", side_effect=error) as open_url:
            with self.assertRaisesRegex(RuntimeError, r"ENTSO-E HR 2020-01: TLS .*H2RES_CA_BUNDLE.*01\.xml") as caught:
                demand.download_month("HR", 2020, 1, "private-token", Path(folder), False)
            open_url.assert_called_once()
            self.assertNotIn("private-token", str(caught.exception))
            self.assertFalse(list(Path(folder).rglob("*.xml")))

    def test_entsoe_invalid_xml_does_not_replace_cached_month(self):
        with TemporaryDirectory() as folder, \
             patch.object(source_downloads, "urlopen", return_value=io.BytesIO(b"<html/>")):
            cache = Path(folder)
            previous = cache / "HR/2020/01.xml"
            previous.parent.mkdir(parents=True)
            previous.write_bytes(b"valid cached data")
            with self.assertRaisesRegex(RuntimeError, "did not contain a load period"):
                demand.download_month("HR", 2020, 1, "private-token", cache, True)
            self.assertEqual(previous.read_bytes(), b"valid cached data")

    def test_gui_can_reuse_full_cache_for_countries_in_custom_map(self):
        with TemporaryDirectory() as folder:
            data_dir = Path(folder)
            zone_map = data_dir / "zones.csv"
            zone_map.write_text("country,nuts3,zone\nHR,HR050,Croatia\nSI,SI031,Slovenia\n")
            config = dict(sector_power=True, countries="ALL", spatial_level="custom", zone_map=zone_map,
                          electricity_demand_year="2020", data_root=folder)
            for country in ("HR", "SI"):
                for month in range(1, 13):
                    path = demand.month_path(data_dir / "entsoe_load", country, 2020, month)
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(b"<fixture>" + b" " * 100 + b"</fixture>")
            self.assertEqual(missing_source_tokens(config, {}), [])
            self.assertEqual(len(missing_source_tokens(dict(config, refresh_sources=True), {})), 1)
            path.unlink()
            self.assertEqual(len(missing_source_tokens(config, {})), 1)

    def test_transport_refresh_retries_503_then_uses_bundled_raster(self):
        name = "oil_tra_demand_2019.tif"
        url = f"{transport.RASTER_BASE_URL}/{name}"
        error = HTTPError(url, 503, "Unavailable", {"Retry-After": "2"}, None)
        with TemporaryDirectory() as folder, \
             patch.object(source_downloads, "urlopen", side_effect=error) as open_url, \
             patch.object(source_downloads.time, "sleep") as sleep:
            result = transport.eigl_raster(name, Path(folder), True)
            self.assertEqual(result, transport.EIGL_RASTERS / name)
            self.assertFalse((Path(folder) / name).exists())
        self.assertEqual(open_url.call_count, 4)
        self.assertEqual([call.args for call in sleep.call_args_list], [(2,), (2,), (2,)])

    def test_transport_failed_refresh_preserves_cached_file(self):
        with TemporaryDirectory() as folder, \
             patch.object(source_downloads, "urlopen", side_effect=IncompleteRead(b"partial")), \
             patch.object(source_downloads.time, "sleep"):
            previous = Path(folder) / "source.bin"
            previous.write_bytes(b"previous")
            with self.assertRaises(source_downloads.SourceDownloadError):
                transport.download_file("https://example.test/source.bin", previous, True)
            self.assertEqual(previous.read_bytes(), b"previous")
            self.assertEqual(list(previous.parent.iterdir()), [previous])


if __name__ == "__main__":
    unittest.main()
