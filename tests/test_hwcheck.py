from smpak import hwcheck, sysex
from smpak.transport import VirtualCart


class Recorder(VirtualCart):
    def __init__(self, **kw):
        super().__init__(**kw)
        self.sent = []

    def send(self, msg):
        self.sent.append(bytes(msg))
        super().send(msg)


def run_check(answers, **cart):
    cart = Recorder(**cart)
    hc = hwcheck.HardwareCheck(cart, pace=0)
    steps = []
    it = iter(answers)
    while hc.current != "done":
        steps.append(f"{hc.current}#{hc.attempt}")
        before = len(cart.sent)
        auto = hc.run()
        hc.answer(None if hc.step().automatic else next(it))
        assert auto is not None or len(cart.sent) > before      # every listening test sends something
    return hc, cart, steps


def ccs(cart, num):
    return [m for m in cart.sent if m[0] & 0xF0 == 0xB0 and m[1] == num]


def test_happy_path_uploads_kit_and_sets_profile():
    hc, cart, steps = run_check([0, 0, 0, 0])
    assert steps == ["link#0", "upload#0", "note#0", "engine#0", "grains#0", "echo#0"]
    p = hc.profile
    assert p.two_way and p.dir_mode == "cc" and p.mask_in_msb is False and p.grain_switch == "clean" and p.echo == "ok"
    for sl in hc.kit.slots:                                     # the kit really landed on the cart
        assert cart.sample(sl.slot)[0] == sl.brr
    assert cart.dsp[0x5D] == hc.kit.dir_page
    # voices were reserved (mask 0x80) and released at the end (mask 0)
    values = [(a[2] << 7) | b[2] for a, b in zip(ccs(cart, 6), ccs(cart, 38))]   # 14-bit NRPN values
    assert 0x80 in values and values[-1] == 0
    assert "Voice mask in MSB” OFF" in p.summary()


def test_fallbacks_page1_msb_and_flg():
    # beep silent first (-> official layout), then heard; engine cut out (-> MSB), then steady;
    # grains clicky; echo silent (-> FLG), then heard
    hc, cart, steps = run_check([1, 0, 1, 0, 1, 1, 0])
    assert steps == ["link#0", "upload#0", "note#0", "upload#0", "note#0", "engine#0", "engine#1",
                     "grains#0", "echo#0", "echo#1"]
    p = hc.profile
    assert p.dir_mode == "page1" and p.mask_in_msb is True and p.grain_switch == "clicks" and p.echo == "needs_flg"
    assert hc.kit.dir_page == 1
    flg = [m for m in cart.sent if m[0] == 0xB0 and m[1] in sysex.DSP_GLOBAL_CC["FLG"]]
    assert flg and flg[-1][2] == 0
    # MSB convention puts the 8 mask bits at the top of the 14-bit value: 0x80 << 6
    msb_sets = [(a[2] << 7) | b[2] for a, b in zip(ccs(cart, 6), ccs(cart, 38))]
    assert (0x80 << 6) in msb_sets


def test_dead_end_and_one_way_link():
    hc, cart, steps = run_check([1, 1], silent=True)
    assert hc.profile.two_way is False and hc.profile.dir_mode is None
    assert "stayed silent in both layouts" in hc.profile.summary()
    assert hwcheck.Profile.from_json(hc.profile.to_json()).two_way is False


def test_echo_respects_esa_wait_order():
    hc, cart, _ = run_check([0, 0, 0, 0])
    i_edl = max(i for i, m in enumerate(cart.sent) if m[0] & 0xF0 == 0xB0 and m[1] == 90)
    i_esa = max(i for i, m in enumerate(cart.sent) if m[0] & 0xF0 == 0xB0 and m[1] in (3, 35))
    assert i_edl < i_esa                                        # delay set before the buffer moves
