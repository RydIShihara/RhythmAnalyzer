import math
from rhythm_parser.games.arcaea.aff import audio_times

def playback_hits(config):
    """One sound list for playback/export; AFF group state owns Arcaea audio."""
    if config.is_maimai:
        from rhythm_parser.games.maimai.mai import playback
        return playback(config.processed_path, config.offset)
    if config.is_phi:
        from rhythm_parser.games.phigros.phi import playback
        return playback(config.phi_path, config.offset)
    else:
        taps, arcs, _ = audio_times(config.aff_path)
        hits = [(float(time), 'tap') for time in taps]
        hits.extend((float(time), 'arc') for time in arcs)
        # noinput timestamps are never a mute mask for other objects. The AFF
        # reader already excludes that group and deduplicates noinoput hits.
        return sorted(hits)


def _base_path(config):
    base = next((config.chart_dir / f'base.{suffix}' for suffix in ('ogg', 'mp3', 'wav')
                 if (config.chart_dir / f'base.{suffix}').is_file()), None)
    if base is None:
        raise ValueError('没有找到 base.ogg、base.mp3 或 base.wav')
    return base


def mix_hits(base, sounds, hits):
    """Add short sample slices without copying the whole song per note."""
    import numpy as np
    from pydub import AudioSegment
    from rhythm_parser.runtime import tqdm

    segments = [base, *sounds.values()]
    rate = max(sound.frame_rate for sound in segments)
    channels = max(sound.channels for sound in segments)
    width = max(sound.sample_width for sound in segments)
    dtype = {1: np.dtype('i1'), 2: np.dtype('<i2'), 4: np.dtype('<i4')}[width]

    def samples(sound):
        sound = sound.set_frame_rate(rate).set_channels(channels).set_sample_width(width)
        return np.array(sound.get_array_of_samples(), dtype=np.float64).reshape(-1, channels)

    mixed = samples(base)
    sample_cache = {}
    prepared = {}
    for name, sound in sounds.items():
        if id(sound) not in sample_cache:
            sample_cache[id(sound)] = samples(sound)
        prepared[name] = sample_cache[id(sound)]

    with tqdm(total=len(hits), desc='批量混合打击音') as progress:
        pending = 0
        for time_ms, kind in hits:
            sound = prepared[kind]
            position_ms = int(time_ms)
            position = abs(position_ms) * rate // 1000
            source_start, target_start = (position, 0) if position_ms < 0 else (0, position)
            length = min(len(sound) - source_start, len(mixed) - target_start)
            if length > 0:
                mixed[target_start:target_start+length] += sound[source_start:source_start+length]
            pending += 1
            if pending == 128:
                progress.update(pending)
                pending = 0
        progress.update(pending)

    limits = np.iinfo(dtype)
    np.clip(mixed, limits.min, limits.max, out=mixed)
    return AudioSegment(data=mixed.astype(dtype).tobytes(), sample_width=width,
                        frame_rate=rate, channels=channels)


def _export(config, sounds, hits):
    from pydub import AudioSegment

    base = AudioSegment.from_file(_base_path(config)) + 20 * math.log10(config.volume)
    audio = mix_hits(base, sounds, hits)
    output = config.note_audio_path
    temporary = output.with_suffix('.tmp.ogg')
    try:
        with temporary.open('w+b') as stream:
            audio.export(stream, format='ogg', codec='libvorbis', parameters=['-q:a', '6'])
        temporary.replace(output)
    finally:
        if temporary.exists():
            temporary.unlink()
    print(f'音频文件已保存到 {output}')
    return output


def build_audio(config):
    if config.is_maimai:
        from pydub import AudioSegment
        click = AudioSegment.from_ogg(config.assets_dir / 'note_sounds' / 'click.ogg')
        return _export(config, {'click': click}, playback_hits(config))
    return build_phi_audio(config) if config.is_phi else build_arcaea_audio(config)


def build_arcaea_audio(config):
    from pydub import AudioSegment

    sounds = {'tap': AudioSegment.from_wav(config.assets_dir / 'note_sounds' / 'tap.wav'),
              'arc': AudioSegment.from_wav(config.assets_dir / 'note_sounds' / 'arc.wav')}
    return _export(config, sounds, playback_hits(config))


def build_phi_audio(config):
    from pydub import AudioSegment

    click = AudioSegment.from_ogg(config.assets_dir / 'note_sounds' / 'click.ogg')
    sounds = {'click': click,
              'flick': AudioSegment.from_ogg(config.assets_dir / 'note_sounds' / 'flick.ogg'),
              'drag': AudioSegment.from_ogg(config.assets_dir / 'note_sounds' / 'drag.ogg')}
    return _export(config, sounds, playback_hits(config))
