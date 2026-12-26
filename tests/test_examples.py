import unittest

from lineflow.examples import (
    ComponentAssembly,
    SimpleLine,
    WorkerAssignment,
    SimplestLineWithReturnForPartCarriers,
    DoubleSource,
    MultiProcess,
    WaitingTime,
    MultiSink,
    MultiSourceMultiSink,
    ComplexLine,
    PartDependentProcessLine,
)

from lineflow.examples.complex_line import make_agent
from lineflow.examples.multi_source_multi_sink import make_greedy_policy

class TestExamples(unittest.TestCase):

    def test_component_assembly(self):
        line = ComponentAssembly()
        line.run(simulation_end=400)

    def test_simple_line(self):
        line = SimpleLine()
        line.run(simulation_end=400)

    def test_multiple_assembly(self):
        line = WorkerAssignment()
        line.run(simulation_end=400)

    def test_part_carriers(self):
        line = SimplestLineWithReturnForPartCarriers()
        line.run(simulation_end=400)

    def test_double_source(self):
        line = DoubleSource()
        line.run(simulation_end=400)

    def test_multi_process(self):
        line = MultiProcess(n_processes=2)
        line.run(simulation_end=400)

    def test_waiting_time(self):
        line = WaitingTime()
        line.run(simulation_end=400)

    def test_waiting_with_scale(self):
        line = WaitingTime(
            with_jump=True, 
            t_jump_max=500,
            assembly_condition=1000,
        )
        line.run(simulation_end=1000)

        df = line.get_observations()

        factor = line['Assembly'].factor

        self.assertGreater(df['Assembly_processing_time'].max(), factor*20)

        trigger_time = line['Assembly'].trigger_time
        self.assertLessEqual(trigger_time, 500)

    def test_waiting_time_with_multiple_triggers(self):
        line = WaitingTime(with_jump=True, t_jump_max=200)
        line.run(simulation_end=400)
        time_first = line['Assembly'].trigger_time

        line.reset()
        line.run(simulation_end=400)
        time_second = line['Assembly'].trigger_time

        self.assertTrue(time_first is not None)
        self.assertTrue(time_second is not None)

        self.assertNotEqual(time_first, time_second)

    def test_multi_sink(self):
        line = MultiSink()
        line.run(simulation_end=400)

    def test_multi_source_multi_sink(self):
        line = MultiSourceMultiSink()
        line.run(simulation_end=400)

    def test_multi_source_multi_sink_with_policy(self):
        line = MultiSourceMultiSink(alternate=False, n_sources=3, n_sinks=3)
        self.assertSetEqual(
            {state.name for state in line.state.get_actions()['Switch']},
            {'index_buffer_in', 'index_buffer_out'},
        )
        line.run(simulation_end=2000, agent=make_greedy_policy(3, 3))
        n_parts_greedy = line.get_n_parts_produced()

        # Without control, only the first source and the first sink are used
        line = MultiSourceMultiSink(alternate=False, n_sources=3, n_sinks=3)
        line.run(simulation_end=2000)
        self.assertGreater(n_parts_greedy, line.get_n_parts_produced())

    def test_part_dependent_process_line(self):
        line = PartDependentProcessLine()
        line.run(simulation_end=400)

    def test_complex_line(self):
        line = ComplexLine(n_workers=15, alternate=False, n_assemblies=5)
        agent = make_agent(
            state=line.state,
            ramp_up_waiting_time=10,
            waiting_time=5,
            n_assemblies=5,
            n_workers =15,
            get_max_reward=False,
        )

        line.run(simulation_end=4000, agent=agent)

    def test_complex_line_stops_by_default(self):
        # Assemblies wait for components that the switch cannot deliver, as it is blocked by
        # the full buffers of assemblies that wait for a carrier
        line = ComplexLine(n_workers=15, n_assemblies=5, alternate=True)
        self.assertFalse(line['A0'].scrap_expired_components)

        line.run(simulation_end=2000)
        self.assertEqual(line.get_n_parts_produced(), 0)

        df = line.get_observations()
        cols = [c for c in df.columns if c.startswith('Buffer_Switch') or c.endswith('n_scrap_parts')]
        self.assertTrue((df[df['T_end'] > 1000][cols].nunique() == 1).all())

    def test_complex_line_with_scrapping_of_expired_components(self):
        line = ComplexLine(
            n_workers=15,
            n_assemblies=5,
            alternate=True,
            scrap_expired_components=True,
        )
        self.assertTrue(line['A0'].scrap_expired_components)

        line.run(simulation_end=2000)
        self.assertGreater(line.get_n_parts_produced(), 50)

        # Line is still producing at the end
        df = line.get_observations()
        self.assertGreater(
            df['EOL_n_parts_produced'].iloc[-1],
            df[df['T_end'] <= 1500]['EOL_n_parts_produced'].iloc[-1],
        )
