"""Wire format decoder shared by packet demonstrations and future importers."""

def decode(payload):
    if len(payload) != 20:
        raise ValueError('Expected 20 bytes')
    v = int.from_bytes(payload, 'big')
    def read(pos, width):
        return (v >> (160-pos-width)) & ((1<<width)-1)
    def fields(items):
        return {name:read(pos,width) for name,pos,width in items}
    result = fields([('start_time_ms',0,22),('sensor_type',22,3)])
    if result['sensor_type'] != 0:
        return result
    result['clipping'] = read(25,1)
    slow = fields([('start_level',26,8),('end_level',34,8),('peak_level',42,8),('peak_offset',50,12),('width_left',62,12),('width_right',74,12),('low_share',86,6),('mid_share',92,6)])
    slow['high_share'] = 63-slow['low_share']-slow['mid_share']
    kind = read(98,2)
    impulse = {'type':('none','single','dual','periodic')[kind]}
    if kind == 1:
        impulse.update(fields([('peak_offset',100,12),('peak_level',112,8),('duration',120,8),('attack_time',128,7),('decay_time',135,7),('dominant_frequency',142,6),('low_share',148,6),('mid_share',154,6)]))
        impulse['high_share'] = 63-impulse['low_share']-impulse['mid_share']
    elif kind == 2:
        impulse.update(fields([('peak_offset_1',100,12),('peak_level_1',112,8),('dominant_frequency_1',120,6),('duration_1',126,3),('peak_offset_2',129,12),('peak_level_2',141,8),('dominant_frequency_2',149,6),('duration_2',155,3),('extra_count',158,2)]))
    elif kind == 3:
        impulse.update(fields([('first_peak_offset',100,12),('mean_period',112,12),('impulse_count',124,8),('mean_peak_level',132,8),('period_jitter',140,8),('mean_duration',148,6),('dominant_frequency',154,6)]))
    result.update(slow_envelope=slow,impulse_block=impulse)
    return result


def decode_hex(text):
    """Return the original bytes and decoded wire fields."""
    payload = bytes.fromhex(text)
    return payload, decode(payload)
