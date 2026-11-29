"""Independent BTC/ETH RSI14 historical long-only simulation. No order API."""
import math

STRATEGY_ID = 'rsi14_5m_trailing_v6'


def number(value, label, lo, hi, include_lo=False):
    try:
        value = float(value)
    except (TypeError, ValueError):
        raise ValueError(label + '必须为数字')
    if not math.isfinite(value) or not ((value >= lo if include_lo else value > lo) and value <= hi):
        raise ValueError(label + '超出允许范围')
    return value


def trailing_bar(position, bar):
    """Evaluate both OHLC extreme-order paths; choose the lower bar-end value.

    An exit vs hold disagreement is scored by exit price vs closing mark. No
    future candles select the path. OHLC cannot prove the actual tick sequence.
    """
    def path(points):
        p=dict(position)
        level=max(p['stop_price'],p['peak_price']*.97 if p['trailing_active'] else 0)
        if points[0]<=level:
            return p, points[0], 'trailing_stop' if p['trailing_active'] else 'stop_loss'
        for price in points:
            if price>=p['target_price']:p['trailing_active']=True
            if price>p['peak_price']:p['peak_price']=price
            level=max(p['stop_price'],p['peak_price']*.97 if p['trailing_active'] else 0)
            if price<=level:
                return p,level,'trailing_stop' if p['trailing_active'] else 'stop_loss'
        return p,None,None
    a=path([bar['open'],bar['high'],bar['low'],bar['close']])
    b=path([bar['open'],bar['low'],bar['high'],bar['close']])
    uncertain=(a[1],a[2])!=(b[1],b[2])
    # Compare realized exit to close when one path remains open.
    chosen=min((a,b),key=lambda z:z[1] if z[1] is not None else bar['close'])
    return (*chosen,uncertain)


def wilder_rsi(closes, period=14):
    values=[None]*len(closes)
    if len(closes)<=period:return values
    gains=[max(closes[i]-closes[i-1],0) for i in range(1,period+1)]
    losses=[max(closes[i-1]-closes[i],0) for i in range(1,period+1)]
    gain=math.fsum(gains)/period;loss=math.fsum(losses)/period
    def value():
        if gain==0 and loss==0:return 50.0
        if loss==0:return 100.0
        return 100-100/(1+gain/loss)
    values[period]=value()
    for i in range(period+1,len(closes)):
        change=closes[i]-closes[i-1]
        gain=(gain*(period-1)+max(change,0))/period
        loss=(loss*(period-1)+max(-change,0))/period
        values[i]=value()
    return values


def simulate(candles, *, fee_rate=.0005, slippage=.0002):
    fee = number(fee_rate, '单边手续费', 0, .05, True)
    slip = number(slippage, '单边滑点', 0, .05, True)
    bars=[]
    for row in candles:
        if str(row.get('confirm', '1')) != '1':
            continue
        b={'time':int(row['time'])}
        for k in ('open','high','low','close'):
            b[k]=number(row[k], k, 0, 1e12)
        if not b['low'] <= min(b['open'],b['close']) <= max(b['open'],b['close']) <= b['high']:
            raise ValueError('OHLC价格范围不合法')
        if bars and b['time']-bars[-1]['time']!=300:
            raise ValueError('5分钟K线有缺口、重复或逆序，停止回测')
        bars.append(b)
    if len(bars)<16:
        raise ValueError('至少需要16根连续且已收盘的5分钟K线')
    closes=[b['close'] for b in bars]
    rsi=wilder_rsi(closes,14)
    pos=None;pending=None;trades=[];markers=[];equity=[]
    realized=invested=peak=max_dd=0.;entries=blocked=ambiguous=0

    def close(bar, price, reason, dual=False):
        nonlocal pos, realized, ambiguous
        fill=price*(1-slip);exit_fee=pos['quantity']*fill*fee
        pnl=pos['quantity']*fill-exit_fee-10
        trades.append(dict(pos,sell_time=bar['time'],sell_price=fill,exit_fee=exit_fee,
                           money=pnl,return_pct=pnl/10*100,status='closed',reason=reason,ambiguous=dual))
        realized+=pnl;ambiguous+=int(dual)
        markers.append({'time':bar['time'],'position':'aboveBar','shape':'arrowDown',
                        'color':'#ef5350' if reason=='stop_loss' else '#26a69a',
                        'text':{'stop_loss':'止损','trailing_stop':'移动止盈','rsi_low':'RSI低于30'}[reason]})
        pos=None

    for i,b in enumerate(bars):
        # Signals use only the previous fully closed 5-minute candle.
        if pos:
            level=max(pos['stop_price'],pos['peak_price']*.97 if pos['trailing_active'] else 0)
            if b['open']<=level:
                close(b,b['open'],'trailing_stop' if pos['trailing_active'] else 'stop_loss')
            elif pending=='sell':
                close(b,b['open'],'rsi_low')
        if pending=='buy':
            if pos:
                blocked+=1
            else:
                entry=b['open']*(1+slip);qty=10/(entry*(1+fee));entries+=1;invested+=10
                pos={'id':entries,'buy_time':b['time'],'signal_time':b['time'],
                     'buy_price':entry,'quantity':qty,'entry_fee':qty*entry*fee,'budget':10,
                     'target_price':entry*1.10,'stop_price':entry*.95,
                     'peak_price':entry,'trailing_active':False}
                markers.append({'time':b['time'],'position':'belowBar','shape':'arrowUp','color':'#f0b90b','text':'RSI>70 买10U'})
        if pos:
            pos,exit_price,reason,uncertain=trailing_bar(pos,b)
            if exit_price is not None:
                close(b,exit_price,reason,uncertain)
        net=realized+(pos['quantity']*b['close']*(1-fee)-10 if pos else 0)
        peak=max(peak,net);max_dd=max(max_dd,peak-net)
        equity.append({'time':b['time'],'value':net})
        pending=None
        if rsi[i] is not None:
            if rsi[i]>70:
                if pos:blocked+=1
                else:pending='buy'
            elif rsi[i]<30 and pos:
                pending='sell'
    opened=[dict(pos,status='open',mark_price=bars[-1]['close'],
                 money=pos['quantity']*bars[-1]['close']*(1-fee)-10)] if pos else []
    floating=sum(p['money'] for p in opened);total=realized+floating
    return {'strategy':STRATEGY_ID,'period':'5','parameters':{'rsi_period':14,'rsi_smoothing':'Wilder','buy_rsi_above':70,'sell_rsi_below':30,
            'trade_usdt':10,'trailing_activation':.10,'trailing_drawdown':.03,'stop_loss':.05,'fee_rate':fee,'slippage':slip,'leverage':1},
            'stats':{'entries':entries,'trades':len(trades),'open_count':len(opened),
                     'win_rate':sum(t['money']>0 for t in trades)/len(trades)*100 if trades else None,
                     'invested':invested,'realized':realized,'unrealized':floating,'total_money':total,
                     'return_pct':total/invested*100 if invested else None,'max_dd':max_dd,
                     'blocked_signals':blocked,'ambiguous_bars':ambiguous},
            'kline':bars,'rsi':[{'time':b['time'],'value':v} for b,v in zip(bars,rsi) if v is not None],
            'markers':markers,'trades':trades,'open_positions':opened,'equity':equity,
            'start':bars[0]['time'],'end':bars[-1]['time'],'bar_count':len(bars),
            'limitations':['仅历史模拟。使用OKX USDT永续公开价格，按无杠杆等额买币模型计算，不下真实订单，未计资金费率。',
              '5分钟收盘价计算Wilder RSI14；RSI严格高于70买入，严格低于30卖出，等于阈值不触发；不要求穿越。前14个变化用于初始均值。',
              '收盘确认RSI信号，下一根开盘按市价加滑点买卖；另按激活后的3%移动止盈或-5%止损退出，最后一根信号不虚构成交。',
              'BTC/ETH独立持仓，每币最多一仓；有仓时不再买同一币，不限制另一币种。每笔10 USDT含买入手续费。',
              '达到买价×1.10启动移动止盈，最高价动态更新，从最高价回落3%市价退出；原买价×0.95止损保留。跳空按开盘、触价按阈值扣滑点。',
              '五分钟OHLC无法还原先高后低或先低后高；逐根分别模拟两种极值路径，选择本根末估值较低的结果，分歧交易标记为盘中顺序不确定。并非真实逐笔成交。',
              '胜率按已平仓净盈亏；期末不强制卖出，收益含浮盈亏。收益率以累计投入为分母，不是固定本金账户收益率。',
              '最大回撤按K线收盘净盈亏估值；手续费与滑点为可调假设，非实际账户费率。']}
