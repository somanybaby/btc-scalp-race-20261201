"""BTC scalp race bot for make.fun bars-replay/v1.

Reads newline-delimited JSON from stdin (hello, batch..., done) and answers
each batch with one reply line carrying market orders. Deterministic: no
clock, no environment, no randomness; the same input stream always yields
the same orders.
"""

import json
import sys

SYMBOL = "CBBTC"
MAX_SLIP_BPS = 300


class Bot:
    def __init__(self, hello):
        self.hello = hello
        sym = None
        for entry in hello["symbols"]:
            if entry["symbol"] == SYMBOL:
                sym = entry
                break
        if sym is None:
            sym = hello["symbols"][0]
        self.symbol = sym["symbol"]
        self.price_scale = sym["price_scale"]
        self.qty_scale = sym["qty_scale"]
        self.quote_scale = hello["capital"]["quote_scale"]
        self.warmup = hello.get("warmup_bars", 0)
        self.min_notional = int(hello["fees"]["min_notional_quote_units"])
        self.cash_units = int(hello["capital"]["quote_units"])
        self.equity_units = self.cash_units
        self.pos_qty = 0
        self.pos_cost_units = 0
        self.seq = -1
        self.order_seq = 0
        self.pending = {}
        self.entry_fill_price = None
        self.bars_seen = 0
        self.last_close = None
        # strategy state
        self.closes = []
        self.slow_hist = []
        self.ema_slow = None
        self.ema_fast = None
        self.atr = None
        self.prev_close = None
        self.mode = None
        self.entry_bar = -1
        self.entry_px = 0.0
        self.peak_close = 0.0
        self.last_order_bar = -5
        self.last_exit_bar = -10 ** 9
        self.equity_peak = self.equity_usd()
        self.derisked = False

    # -- unit helpers ---------------------------------------------------
    def px(self, raw):
        return int(raw) / (10 ** self.price_scale)

    def cash_usd(self):
        return self.cash_units / (10 ** self.quote_scale)

    def equity_usd(self):
        return self.equity_units / (10 ** self.quote_scale)

    def pos_qty_float(self):
        return self.pos_qty / (10 ** self.qty_scale)

    def to_units(self, usd):
        return int(usd * (10 ** self.quote_scale))

    # -- wire ------------------------------------------------------------
    def next_id(self):
        self.order_seq += 1
        return "o%d" % self.order_seq

    def buy_order(self, notional_units):
        cid = self.next_id()
        self.pending[cid] = "buy"
        return {
            "side": "buy",
            "client_id": cid,
            "symbol": self.symbol,
            "notional_quote_units": str(int(notional_units)),
            "max_slippage_bps": MAX_SLIP_BPS,
        }

    def sell_order(self, qty_units):
        cid = self.next_id()
        self.pending[cid] = "sell"
        return {
            "side": "sell",
            "client_id": cid,
            "symbol": self.symbol,
            "qty": str(int(qty_units)),
            "max_slippage_bps": MAX_SLIP_BPS,
        }

    def apply_batch(self, batch):
        self.seq = batch["seq"]
        account = batch["account"]
        self.cash_units = int(account["cash_quote_units"])
        self.equity_units = int(account["equity_quote_units"])
        self.pos_qty = 0
        self.pos_cost_units = 0
        for pos in account["positions"]:
            if pos["symbol"] == self.symbol:
                self.pos_qty = int(pos["qty"])
                self.pos_cost_units = int(pos["cost_quote_units"])
        for fill in batch["fills"]:
            cid = fill["client_id"]
            if fill["status"] == "filled" and self.pending.get(cid) == "buy":
                self.entry_fill_price = self.px(fill["price"])
            self.pending.pop(cid, None)
        bar = None
        for item in batch["bars"]:
            if item["symbol"] == self.symbol:
                bar = item
                break
        if bar is not None:
            self.bars_seen += 1
            self.last_close = self.px(bar["c"])
        return bar

    # -- indicators --------------------------------------------------------
    @staticmethod
    def _ema(prev, value, span):
        if prev is None:
            return value
        return prev + (2.0 / (span + 1)) * (value - prev)

    def observe(self, bar):
        close = self.px(bar["c"])
        high = self.px(bar["h"])
        low = self.px(bar["l"])
        self.ema_slow = self._ema(self.ema_slow, close, 120)
        self.ema_fast = self._ema(self.ema_fast, close, 12)
        if self.prev_close is not None:
            true_range = max(high - low, abs(high - self.prev_close),
                             abs(low - self.prev_close))
            self.atr = self._ema(self.atr, true_range, 20)
        self.prev_close = close
        self.closes.append(close)
        if len(self.closes) > 240:
            self.closes.pop(0)
        self.slow_hist.append(self.ema_slow)
        if len(self.slow_hist) > 64:
            self.slow_hist.pop(0)

    def _efficiency_ratio(self, span):
        window = min(span, len(self.closes) - 1)
        if window < 10:
            return 0.0
        seg = self.closes[-window - 1:]
        path = 0.0
        for j in range(1, len(seg)):
            path += abs(seg[j] - seg[j - 1])
        if path <= 0:
            return 0.0
        return (seg[-1] - seg[0]) / path

    def _ret_bps(self, span):
        if len(self.closes) <= span:
            return 0.0
        return (self.closes[-1] / self.closes[-1 - span] - 1.0) * 1e4

    # -- strategy ----------------------------------------------------------
    def decide(self, bar):
        if bar is None:
            return []
        self.observe(bar)
        if self.seq < self.warmup:
            return []
        i = self.bars_seen - 1
        if self.atr is None or i < 15:
            return []
        close = self.last_close
        atr = self.atr
        atr_bps = atr / close * 1e4
        er = self._efficiency_ratio(90)
        if len(self.slow_hist) > 30:
            slope_bps = (self.ema_slow - self.slow_hist[-31]) / close * 1e4 / 30.0
        else:
            slope_bps = 0.0
        z = (close - self.ema_fast) / atr
        z_bps = z * atr_bps
        ret10 = self._ret_bps(10)
        ret30 = self._ret_bps(30)
        equity = self.equity_usd()
        cash = self.cash_usd()
        qty = self.pos_qty_float()
        if equity > self.equity_peak:
            self.equity_peak = equity
        pos_value = qty * close
        pos_frac = pos_value / equity if equity > 0 else 0.0
        since_order = i - self.last_order_bar
        gap_ok = since_order >= 6
        pace_due = since_order >= 9
        size_mult = 0.5 if equity < 0.94 * self.equity_peak else 1.0
        downtrend = (close < self.ema_slow * 0.99 and slope_bps < 0
                     and er < -0.05)
        if ret30 < -40.0 or ret10 < -60.0:
            self.derisked = True
        elif ret30 > -10.0:
            self.derisked = False
        target = (0.45 if self.derisked else 0.75) * size_mult
        vol_core = 3.0 <= atr_bps <= 25.0
        vol_pace = 1.2 <= atr_bps <= 25.0
        orders = []

        def buy(usd):
            units = min(self.to_units(usd), self.cash_units * 98 // 100)
            if units >= self.min_notional:
                orders.append(self.buy_order(units))
                self.last_order_bar = i
                return True
            return False

        def sell_usd(usd):
            want = int(usd / close * (10 ** self.qty_scale))
            units = min(want, self.pos_qty)
            if units <= 0:
                return False
            clears = units >= self.pos_qty
            value_units = int(units / (10 ** self.qty_scale) * close
                              * (10 ** self.quote_scale))
            if clears or value_units >= self.min_notional:
                orders.append(self.sell_order(units))
                self.last_order_bar = i
                return True
            return False

        def sell_all():
            orders.append(self.sell_order(self.pos_qty))
            self.last_exit_bar = i
            self.last_order_bar = i
            self.mode = None

        if self.pos_qty > 0:
            if close > self.peak_close:
                self.peak_close = close
            held = i - self.entry_bar
            gain_bps = (close / self.entry_px - 1.0) * 1e4
            if downtrend:
                sell_all()
                return orders
            if self.mode in ("pace", "bounce"):
                take_profit = max(2.5 * atr_bps, 16.0)
                stop = max(2.0 * atr_bps, 13.0)
                exit_now = False
                if self.mode == "pace":
                    if gain_bps >= take_profit or held >= 14:
                        exit_now = True
                else:
                    if z >= 0.2 and gain_bps >= 8.0:
                        exit_now = True
                    if gain_bps >= take_profit or held >= 16:
                        exit_now = True
                if gain_bps <= -stop:
                    exit_now = True
                if exit_now:
                    sell_all()
                return orders
            if gap_ok or pace_due:
                if pos_frac > target + 0.06:
                    excess = pos_value - target * equity
                    if sell_usd(min(225.0, excess)):
                        return orders
                if z >= 3.0 and z_bps >= 14.0 and pos_frac > 0.5:
                    if sell_usd(150.0 * size_mult):
                        return orders
                if (z <= -1.3 and z_bps <= -11.0 and pos_frac < target
                        and gain_bps > -2.5 * atr_bps):
                    room = target * equity - pos_value + 50.0
                    if buy(min(150.0 * size_mult, room)):
                        return orders
                if pace_due:
                    pace_amt = max(110.0, 120.0 * size_mult)
                    room = 0.85 * equity - pos_value
                    if pos_frac < target and room >= 100.0:
                        if buy(min(pace_amt, room)):
                            return orders
                    if pos_frac > 0.4:
                        if sell_usd(pace_amt):
                            return orders
                    if room >= 100.0:
                        if buy(min(pace_amt, room)):
                            return orders
            return orders

        # flat
        if equity < 0.88 * self.equity_peak:
            return []
        cooled = (i - self.last_exit_bar) >= 5
        core_cooled = (i - self.last_exit_bar) >= 12
        core_ready = (
            i >= 40 and self.bars_seen >= 90 and not downtrend and vol_core
            and core_cooled and er >= 0.12 and slope_bps >= 0.0
            and close > self.ema_slow * 0.995
        )
        if core_ready:
            er_scale = 0.5 + 0.5 * min(1.0, er / 0.2)
            if buy(0.55 * er_scale * size_mult * equity):
                self.entry_bar = i
                self.entry_px = close
                self.peak_close = close
                self.mode = "core"
                return orders
        if cooled and vol_pace and len(self.closes) >= 2:
            prev_close = self.closes[-2]
            mode = None
            chop = er < 0.08
            if pace_due:
                if chop and z <= -2.2:
                    mode = "bounce"
                elif not chop and z > 0 and close > prev_close:
                    mode = "pace"
            if mode is None and since_order >= 11:
                if z <= -1.5:
                    mode = "bounce"
                elif close > prev_close:
                    mode = "pace"
            if mode is None and since_order >= 14:
                mode = "bounce" if z <= -0.5 else "pace"
            if mode is not None and buy(max(100.0, 100.0 * size_mult)):
                self.entry_bar = i
                self.entry_px = close
                self.peak_close = close
                self.mode = mode
        return orders


def main():
    bot = None
    out = sys.stdout
    for raw in sys.stdin.buffer:
        line = raw.strip()
        if not line:
            continue
        msg = json.loads(line.decode("utf-8"))
        kind = msg.get("type")
        if kind == "hello":
            bot = Bot(msg)
        elif kind == "batch":
            if bot is None:
                continue
            bar = bot.apply_batch(msg)
            orders = bot.decide(bar)
            reply = {"type": "reply", "seq": msg["seq"], "orders": orders}
            out.write(json.dumps(reply, separators=(",", ":")) + "\n")
            out.flush()
        elif kind == "done":
            break


if __name__ == "__main__":
    main()
