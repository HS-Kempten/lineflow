import numpy as np
from lineflow.simulation import (
    Line,
    Sink,
    Source,
    Switch,
)


def make_greedy_policy(n_sources, n_sinks):
    def policy(state, env):
        # Fetch from the fullest buffer in and push to the emptiest buffer out
        fills_in = np.array(
            [state[f'Buffer_Source_{i}_to_Switch']['fill'].value for i in range(n_sources)]
        )
        fills_out = np.array(
            [state[f'Buffer_Switch_to_Sink_{i}']['fill'].value for i in range(n_sinks)]
        )
        return {
            'Switch': {
                'index_buffer_in': fills_in.argmax(),
                'index_buffer_out': fills_out.argmin(),
            }
        }
    return policy


class MultiSourceMultiSink(Line):
    """
    Assembly line where multiple sources feed a single switch that distributes
    the carriers onto multiple sinks. Sources and sinks work at different
    speeds, so both the buffer the switch fetches from (`index_buffer_in`) and
    the buffer it pushes to (`index_buffer_out`) have to be controlled.
    """

    def __init__(self, alternate=True, n_sources=3, n_sinks=3, **kwargs):
        self.alternate = alternate
        self.n_sources = n_sources
        self.n_sinks = n_sinks
        super().__init__(**kwargs)

    def build(self):

        switch = Switch(
            'Switch',
            position=(350, 300),
            alternate=self.alternate,
            processing_time=0,
        )

        for i in range(self.n_sources):
            source = Source(
                name=f'Source_{i}',
                processing_time=10+10*i,
                position=(100, 300+100*(i-(self.n_sources-1)/2)),
                processing_std=0,
                unlimited_carriers=True,
                carrier_capacity=1,
                actionable_magazin=False,
                actionable_waiting_time=False,
            )
            source.connect_to_output(switch, capacity=4, transition_time=5)

        for i in range(self.n_sinks):
            sink = Sink(
                name=f'Sink_{i}',
                position=(600, 300+100*(i-(self.n_sinks-1)/2)),
                processing_time=10+15*i,
                processing_std=0,
            )
            sink.connect_to_input(switch, capacity=4, transition_time=5)


if __name__ == '__main__':
    n_sources = 10
    n_sinks = 10
    line = MultiSourceMultiSink(realtime=True, n_sources=n_sources, n_sinks=n_sinks, alternate=False)
    agent = make_greedy_policy(n_sources, n_sinks)
    line.run(simulation_end=20_00, agent=agent, visualize=True)
    print('Produced parts: ', line.get_n_parts_produced())
