# /tests/test_model.py
import numpy as np
import pytest
import torch
from marketmirror.forecast import windows,train,predict,ForecastNet

def test_windows():
    data=np.arange(60).reshape(20,3); x,y=windows(data,4);assert x.shape==(16,4,3);assert np.array_equal(x[0],data[:4]); assert np.array_equal(y[0],data[4])
    with pytest.raises(ValueError):windows(data[:3],4)
    with pytest.raises(ValueError):train(data)
def test_model():
    data=np.random.default_rng(0).normal(.002,.005,(130,3)); net,m=train(data,epochs=2); assert sum(m[k] for k in ('train_windows','validation_windows','test_windows'))==118; assert not m['eligible']; assert len(predict(net,m,data,5))==5
    with pytest.raises(ValueError):predict(net,m,data,121)
    with pytest.raises(ValueError):predict(net,m,data[:2],1)
    with pytest.raises(ValueError):train(data,epochs=0)

@pytest.mark.parametrize('value',[float('nan'),-1.1])
def test_reject_invalid_prediction(value):
    class Invalid(torch.nn.Module):
        def forward(self,x):return torch.tensor([[value,0.,0.]])
    with pytest.raises(ValueError,match='Invalid model output'):
        predict(Invalid(),{'mean':[0,0,0],'sd':[1,1,1],'lookback':2},[[0,0,0],[0,0,0]],1)
