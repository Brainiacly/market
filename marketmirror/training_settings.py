# /marketmirror/training_settings.py
"""Validated training controls shared by the administrator and automatic pipeline."""
from dataclasses import dataclass, asdict
import math


OUTPUT_HEADS={"linear":"Direct linear", "relu":"ReLU", "leaky_relu":"Leaky ReLU", "tanh":"Tanh", "gelu":"GELU"}


@dataclass(frozen=True)
class TrainingSettings:
    learning_rate: float = .003
    hidden: int = 32
    layers: int = 1
    lookback: int = 24
    bias: bool = True
    bias_init: float = 0.0
    patience: int = 100
    min_epochs: int = 100
    checkpoint_recent: int = 5
    checkpoint_best: int = 5
    recovery_attempts: int = 3
    recovery_factor: float = .5
    automatic: bool = False
    output_head: str = "linear"

    def __post_init__(self):
        if self.output_head not in OUTPUT_HEADS:raise ValueError('Unknown output head activation')
        if not math.isfinite(self.learning_rate) or not .000001 <= self.learning_rate <= .1:
            raise ValueError('Alpha (learning rate) must be between 0.000001 and 0.1')
        for name, low, high in (('hidden', 8, 256), ('layers', 1, 4), ('lookback', 2, 600), ('patience', 1, 2000), ('min_epochs', 1, 2000), ('checkpoint_recent',5,50), ('checkpoint_best',5,50), ('recovery_attempts',0,10)):
            value = getattr(self, name)
            if type(value) is not int or not low <= value <= high:
                raise ValueError(f'{name} must be an integer between {low} and {high}')
        if not .1 <= self.recovery_factor <= .9:
            raise ValueError('Recovery factor must be between 0.1 and 0.9')
        if type(self.automatic) is not bool:
            raise ValueError('Automatic training must be enabled or disabled')
        if type(self.bias) is not bool:
            raise ValueError('Bias must be enabled or disabled')
        if not math.isfinite(self.bias_init) or not -1 <= self.bias_init <= 1:
            raise ValueError('Initial bias must be between -1 and 1')

    @classmethod
    def from_form(cls, data, epochs):
        defaults = cls()
        bias = data.get('bias', 'true')
        automatic=data.get('automatic','false')
        if automatic not in ('true','false'):raise ValueError('Invalid training mode')
        if bias not in ('true', 'false'):
            raise ValueError('Invalid bias setting')
        return cls(output_head=data.get('output_head',defaults.output_head),automatic=automatic=='true',learning_rate=float(data.get('learning_rate', defaults.learning_rate)),
                   hidden=int(data.get('hidden', defaults.hidden)),
                   layers=int(data.get('layers', defaults.layers)),
                   lookback=int(data.get('lookback', defaults.lookback)),
                   bias=bias == 'true', bias_init=float(data.get('bias_init', defaults.bias_init)),
                   patience=int(data.get('patience', defaults.patience)),
                   min_epochs=int(data.get('min_epochs', min(defaults.min_epochs, epochs))),
                   checkpoint_recent=int(data.get('checkpoint_recent',defaults.checkpoint_recent)),
                   checkpoint_best=int(data.get('checkpoint_best',defaults.checkpoint_best)),
                   recovery_attempts=int(data.get('recovery_attempts',defaults.recovery_attempts)),
                   recovery_factor=float(data.get('recovery_factor',defaults.recovery_factor)))

    def train_kwargs(self, epochs):
        result = asdict(self)
        for key in ('checkpoint_recent','checkpoint_best','recovery_attempts','recovery_factor','output_head'):result.pop(key)
        result['min_epochs'] = min(self.min_epochs, epochs)
        if not self.automatic:result.pop('automatic')
        return result
