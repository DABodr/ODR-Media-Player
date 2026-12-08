import shlex
import unittest
from dataclasses import replace

from encodeur_dab_app.app_config import AppConfig
from encodeur_dab_app.encoder import (
    EncoderOptions,
    build_audio_cmd,
    make_output_uri,
    output_label,
    output_protocol_index,
    output_target,
)


def options(**changes):
    base = EncoderOptions(
        loop_card=0, codec_index=1, channels_index=1, bitrate="48", samplerate_text="48000 Hz",
        gain=0, silence=180, zmq_out="tcp://10.0.0.1:9000", pad_len="58",
        default_dls_text="", force_default_dls=False, dls_from_file=False, dl_plus=False,
        sls_enabled=False, sls_title_card=False, sls_default_logo=False, slide_dir="", slide_wait=10,
    )
    return replace(base, **changes)


def args(opts):
    return shlex.split(build_audio_cmd(opts))


class OutputUriTest(unittest.TestCase):
    def test_protocols(self):
        self.assertEqual(make_output_uri(0, "mux", 9000), "tcp://mux:9000")
        self.assertEqual(make_output_uri(1, "mux", 9001), "udp://mux:9001")
        self.assertEqual(make_output_uri(2, "mux", 9002), "edi+tcp://mux:9002")
        self.assertEqual(make_output_uri(0, " ", 0), "tcp://localhost:9000")
        for index in range(3):
            self.assertEqual(output_protocol_index(make_output_uri(index, "h", 1)), index)
        self.assertEqual(output_protocol_index("garbage"), 0)
        self.assertEqual(output_label("edi+tcp://h:1"), "EDI (tcp)")

    def test_targets(self):
        self.assertEqual(output_target("tcp://h:1"), ("-o", "tcp://h:1"))
        self.assertEqual(output_target("udp://h:2"), ("-e", "udp://h:2"))
        self.assertEqual(output_target("edi+tcp://h:3"), ("-e", "tcp://h:3"))


class BuildAudioCmdTest(unittest.TestCase):
    def test_existing_configs_unchanged(self):
        # exact command of v1.1.4 for ZMQ and EDI/UDP (old configs must not change)
        self.assertEqual(
            build_audio_cmd(options()),
            "odr-audioenc --sbr -l -d plughw:0,1,0 -D -c 2 -b 48 -r 48000 -g 0 -o tcp://10.0.0.1:9000",
        )
        self.assertEqual(
            build_audio_cmd(options(zmq_out="udp://10.0.0.1:9001", default_dls_text="x")),
            "odr-audioenc --sbr -l -d plughw:0,1,0 -D -c 2 -b 48 -r 48000 -g 0 -e udp://10.0.0.1:9001 "
            "-p 58 -P dab-encodeur",
        )

    def test_edi_tcp(self):
        a = args(options(zmq_out="edi+tcp://mux.example:9002"))
        self.assertIn("-e", a)
        self.assertEqual(a[a.index("-e") + 1], "tcp://mux.example:9002")
        self.assertNotIn("-o", a)

    def test_second_output(self):
        a = args(options(zmq_out2="udp://backup:9003"))
        self.assertEqual(a[a.index("-o") + 1], "tcp://10.0.0.1:9000")
        self.assertEqual(a[a.index("-e") + 1], "udp://backup:9003")
        # same as the first one: ignored
        a = args(options(zmq_out2="tcp://10.0.0.1:9000"))
        self.assertEqual(a.count("-o"), 1)

    def test_edi_options_only_with_edi(self):
        zmq_only = args(options(edi_identifier="Radio X", edi_fec=2))
        self.assertFalse(any(x.startswith("--identifier") or x.startswith("--fec") for x in zmq_only))

        udp = args(options(zmq_out="udp://m:1", edi_identifier="Radio X", edi_fec=2))
        self.assertIn("--identifier=Radio X", udp)
        self.assertIn("--fec=2", udp)

        tcp = args(options(zmq_out="edi+tcp://m:1", edi_identifier="R" * 40, edi_fec=2))
        self.assertIn("--identifier=" + "R" * 32, tcp)
        self.assertFalse(any(x.startswith("--fec") for x in tcp))   # PFT is for UDP only

    def test_pad_after_outputs(self):
        a = args(options(zmq_out2="edi+tcp://b:2", default_dls_text="x"))
        self.assertEqual(a[-4:], ["-p", "58", "-P", "dab-encodeur"])


class ConfigCompatTest(unittest.TestCase):
    def test_old_config_defaults(self):
        config = AppConfig.from_storage({"ZmqOut": "udp://m:1"}, [])
        self.assertEqual((config.zmq_out2, config.edi_identifier, config.edi_fec), ("", "", 0))
        stored = AppConfig.from_storage(
            {"ZmqOut2": "edi+tcp://b:2", "EdiIdentifier": "X", "EdiFec": "3"}, []
        ).to_storage()[0]
        self.assertEqual((stored["ZmqOut2"], stored["EdiIdentifier"], stored["EdiFec"]), ("edi+tcp://b:2", "X", "3"))


if __name__ == "__main__":
    unittest.main()
