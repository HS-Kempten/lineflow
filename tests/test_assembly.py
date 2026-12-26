import unittest
from lineflow.simulation import (
    Buffer,
    Assembly,
    Source,
    Sink,
    Line,
    Magazine,
)


class SimpleLine(Line):

    def build(self):

        # Configure a simple line
        buffer_2 = Buffer('Buffer2', capacity=5, transition_time=5, put_std=0)
        buffer_3 = Buffer('Buffer3', capacity=5, transition_time=5, put_std=0)
        buffer_4 = Buffer('Buffer4', capacity=5, transition_time=5, put_std=0)

        Source(
            'Source',
            processing_time=2,
            processing_std=0,
            buffer_out=buffer_2,
            unlimited_carriers=True,
            carrier_capacity=2,
            position=(100, 100),
        )

        Source(
            'Component Source',
            processing_time=2,
            processing_std=0,
            buffer_out=buffer_3,
            position=(300, 400),
            carrier_specs={
                'A': {'Part': {'Assembly': {"assembly_condition": 10}}}
            },
            unlimited_carriers=True,
            carrier_capacity=1,
        )

        Assembly(
            'Assembly',
            buffer_in=buffer_2,
            buffer_out=buffer_4,
            buffer_component=buffer_3,
            position=(300, 200),
        )

        Sink(
            'Sink',
            buffer_in=buffer_4,
            processing_time=1,
            processing_std=0,
            position=(600, 200),
        )


class SimpleLineWithValidProcessingCondition(Line):

    def build(self):

        # Configure a simple line
        buffer_1 = Buffer('Buffer1', capacity=5, transition_time=5, put_std=0)
        buffer_2 = Buffer('Buffer2', capacity=5, transition_time=5, put_std=0)
        buffer_3 = Buffer('Buffer3', capacity=5, transition_time=5, put_std=0)
        buffer_4 = Buffer('Buffer4', capacity=5, transition_time=5, put_std=0)
        buffer_5 = Buffer('Buffer5', capacity=5, transition_time=5, put_std=0)

        Magazine(
            'Magazine Source',
            buffer_out=buffer_1,
            carrier_capacity=2,
            position=(100, 100),
        )

        Magazine(
            'Magazine Component Source',
            buffer_out=buffer_5,
            carrier_capacity=1,
            position=(500, 500),
        )

        Source(
            'Source',
            processing_time=2,
            processing_std=0,
            buffer_in=buffer_1,
            buffer_out=buffer_2,
            position=(300, 100),
        )

        Source(
            'Component Source',
            processing_time=2,
            processing_std=0,
            buffer_in=buffer_5,
            buffer_out=buffer_3,
            position=(300, 400),
            carrier_specs={
                'A': {'Part': {'Assembly': {"assembly_condition": 14}}}
            },
        )

        Assembly(
            'Assembly',
            buffer_in=buffer_2,
            buffer_out=buffer_4,
            buffer_component=buffer_3,
            position=(500, 100),
            processing_std=0,
        )

        Sink(
            'Sink',
            buffer_in=buffer_4,
            processing_time=1,
            processing_std=0,
            position=(700, 100),
        )



class SimpleLineWithSendingBack(Line):

    def build(self):

        # Configure a simple line
        buffer_1 = Buffer('Buffer1', capacity=5, transition_time=5, put_std=0)
        buffer_2 = Buffer('Buffer2', capacity=5, transition_time=5, put_std=0)
        buffer_3 = Buffer('Buffer3', capacity=5, transition_time=5, put_std=0)
        buffer_4 = Buffer('Buffer4', capacity=5, transition_time=5, put_std=0)
        buffer_5 = Buffer('Buffer5', capacity=5, transition_time=5, put_std=0)
        buffer_6 = Buffer('Buffer6', capacity=5, transition_time=5, put_std=0)

        Magazine(
            'Magazine Source',
            buffer_out=buffer_1,
            carriers_in_magazine=1,
            unlimited_carriers=False,
        )
        Magazine(
            'Magazine Component Source',
            buffer_out=buffer_6,
            carriers_in_magazine=1,
            unlimited_carriers=False,
        )

        Source(
            'Source',
            processing_time=2,
            processing_std=0,
            buffer_in=buffer_1,
            buffer_out=buffer_2,
            position=(100, 200),
        )

        Source(
            'Component Source',
            processing_time=2,
            processing_std=0,
            buffer_out=buffer_3,
            buffer_in=buffer_5,
            position=(300, 400),
            carrier_specs={
                'A': {'Part': {'Assembly': {"assembly_condition": 5}}}
            },
        )

        Assembly(
            'Assembly',
            buffer_in=buffer_2,
            buffer_out=buffer_4,
            buffer_component=buffer_3,
            buffer_return=buffer_5,
            position=(300, 200),
            processing_std=0,
        )

        Sink(
            'Sink',
            buffer_in=buffer_4,
            processing_time=1,
            processing_std=0,
            position=(600, 200),
        )


class LineWithWaitingComponents(Line):
    """
    Components arrive at the assembly long before the first carrier does. The source of the
    carriers waits `waiting_time` before it creates a carrier.
    """

    def __init__(
        self,
        scrap_expired_components=False,
        assembly_condition=10,
        waiting_time=50,
        processing_time_sink=1,
        with_return=False,
        *args,
        **kwargs,
    ):
        self.scrap_expired_components = scrap_expired_components
        self.assembly_condition = assembly_condition
        self.waiting_time = waiting_time
        self.processing_time_sink = processing_time_sink
        self.with_return = with_return
        super().__init__(*args, **kwargs)

    def build(self):

        source = Source(
            'Source',
            processing_time=2,
            processing_std=0,
            waiting_time=self.waiting_time,
            unlimited_carriers=True,
            carrier_capacity=2,
            position=(100, 200),
        )

        component_source = Source(
            'Component Source',
            processing_time=2,
            processing_std=0,
            unlimited_carriers=not self.with_return,
            carrier_capacity=1,
            position=(300, 400),
            carrier_specs={
                'A': {'Part': {'Assembly': {"assembly_condition": self.assembly_condition}}}
            },
        )

        assembly = Assembly(
            'Assembly',
            processing_std=0,
            position=(300, 200),
            scrap_expired_components=self.scrap_expired_components,
        )

        sink = Sink(
            'Sink',
            processing_time=self.processing_time_sink,
            processing_std=0,
            position=(600, 200),
        )

        assembly.connect_to_input(source, capacity=5, transition_time=5, put_std=0)
        assembly.connect_to_component_input(
            component_source, capacity=5, transition_time=5, put_std=0,
        )
        assembly.connect_to_output(sink, capacity=2, transition_time=5, put_std=0)

        if self.with_return:
            # A single component carrier circulates between component source and assembly
            magazine = Magazine(
                'Magazine',
                carriers_in_magazine=1,
                unlimited_carriers=False,
                carrier_capacity=1,
                position=(500, 400),
            )
            component_source.connect_to_input(magazine, capacity=2, transition_time=1, put_std=0)
            assembly.connect_to_component_return(
                magazine, capacity=2, transition_time=1, put_std=0,
            )


class TestAssembly(unittest.TestCase):

    def setUp(self):
        self.line = SimpleLine(realtime=False)
        self.line.build()
        self.line.run(simulation_end=50)

        self.df = self.line.get_observations('Assembly')

        self.valid_line = SimpleLineWithValidProcessingCondition()
        self.valid_line.build()
        self.valid_line.run(simulation_end=50)
        self.df_valid = self.valid_line.get_observations('Assembly')

        self.back_line = SimpleLineWithSendingBack()
        self.back_line.build()
        self.back_line.run(simulation_end=75)
        self.df_back = self.back_line.get_observations('Assembly')

    def test_transition_time(self):
        # processing(2) + 1 (put) + 5 (transition) + 1 (get)

        self.assertEqual(
            self.df[
                (self.df['carrier'].shift() != self.df['carrier']) &
                (~self.df['carrier'].isnull())
            ].iloc[0]["T_end"],
            9,
        )

        # 2 (get carrier) + 1 (put) + 5 (transition) + 1 (get) + 2 (creation) +
        # 1 (put) + 5 (transition)+ 1 (get carrier) + 1 (get carrier component)
        # 5 (processing) + 1 (put) + 1 (get next one)
        self.assertEqual(
            self.df_valid[
                (self.df_valid['carrier'] == 'Magazine Source_2') &
                (self.df_valid['carrier_component'] == 'Magazine Component Source_2')
            ].iloc[0]["T_start"],
            26
        )

    def test_assembly_condition(self):
        # Should only have one carrier + None
        self.assertEqual(len(self.df["carrier"].unique()), 2)
        

        # Should have multiple carrier_components
        self.assertGreater(len(self.df["carrier_component"].unique()), 2)


class TestMultilpleComponentBuffers(unittest.TestCase):

    class AssemblyWithMultipleComponentBuffers(Line):

        def __init__(self, scrap_expired_components=False, *args, **kwargs):
            self.scrap_expired_components = scrap_expired_components
            super().__init__(*args, **kwargs)

        def build(self):
    
            source_main = Source(
                'Source',
                processing_time=2,
                processing_std=0,
                unlimited_carriers=True,
                carrier_capacity=1+3,
                position=(100, 200),
            )
    
            assembly = Assembly(
                'A',
                position=(300, 200),
                scrap_expired_components=self.scrap_expired_components,
            )
    
    
            sc_1 = Source('SC1',
                unlimited_carriers=True,
                position=(220, 400),
                processing_time=7,
                nok_probability=0.2,
                carrier_specs={
                    'T1': {'Part1': {'A': {"extra_processing_time": 1}}},
                    'T2': {'Part1': {'A': {"extra_processing_time": 4}}}
                },
            ) 
    
            sc_2 = Source('SC2',
                unlimited_carriers=True,
                position=(300, 400),
                processing_time=2,
                nok_probability=0.1,
                carrier_specs={
                    'T1': {'Part2': {'A': {"extra_processing_time": 4}}},
                    'T2': {'Part2': {'A': {"extra_processing_time": 2}}}
                },
            ) 
    
            sc_3 = Source('SC3',
                position=(380, 400),
                processing_time=5,
                unlimited_carriers=True,
                carrier_specs={
                    'T1': {'Part3': {'A': {"extra_processing_time": 3}}},
                },
            ) 
    
            assembly.connect_to_component_input(sc_1, capacity=4)
            assembly.connect_to_component_input(sc_2, capacity=4)
            assembly.connect_to_component_input(sc_3, capacity=4)
    
            sink = Sink(
                'Sink',
                processing_time=1,
                processing_std=0,
                position=(600, 200),
            )
            assembly.connect_to_input(source_main)
            assembly.connect_to_output(sink)
    
    def test_run(self):
        line = TestMultilpleComponentBuffers.AssemblyWithMultipleComponentBuffers()
        line.run(400, visualize=False)
        df = line.get_observations('A')
        self.assertGreaterEqual(df.n_scrap_parts.max(), 1)

    def test_run_with_scrapping_of_expired_components(self):
        line = TestMultilpleComponentBuffers.AssemblyWithMultipleComponentBuffers(
            scrap_expired_components=True,
        )
        # Carriers are full after one component of each buffer is assembled, hence the run
        # would fail if a carrier gets too many components
        line.run(400, visualize=False)
        df = line.get_observations('A')
        self.assertGreaterEqual(df.n_scrap_parts.max(), 1)
        self.assertGreater(line.get_n_parts_produced(), 0)


class TestScrappingOfExpiredComponents(unittest.TestCase):
    """
    Components are created every 3 time units, need 9 time units to arrive at the assembly and
    have to be assembled within `assembly_condition` time units from their creation.
    """

    def run_line(self, simulation_end, **kwargs):
        line = LineWithWaitingComponents(**kwargs)
        line.run(simulation_end=simulation_end, show_status=False)
        df = line.get_observations('Assembly')
        df['fill'] = line.get_observations('Buffer_Component Source_to_Assembly')['fill']
        return line, df

    def test_components_wait_for_carrier_by_default(self):
        line, df = self.run_line(100)
        self.assertFalse(line['Assembly'].scrap_expired_components)

        # Nothing is scrapped before the first carrier arrives, components pile up in the buffer
        df_without_carrier = df[df['carrier'].isnull()]
        self.assertEqual(df_without_carrier['n_scrap_parts'].max(), 0)
        self.assertEqual(df_without_carrier['fill'].max(), 1)
        self.assertTrue(df_without_carrier['carrier_component'].isnull().all())

        # Expired components are scrapped only once the carrier is there
        self.assertGreater(df['n_scrap_parts'].max(), 0)

    def test_expired_components_are_scrapped_without_carrier(self):
        line, df = self.run_line(100, scrap_expired_components=True)

        df_without_carrier = df[df['carrier'].isnull()]
        self.assertGreater(df_without_carrier['n_scrap_parts'].max(), 10)

        # New components are pulled, so the buffer does not run full
        self.assertGreater(df_without_carrier['carrier_component'].nunique(), 10)
        self.assertLess(df['fill'].max(), 1)

    def test_component_is_scrapped_when_condition_expires(self):
        line, df = self.run_line(30, scrap_expired_components=True)

        # 2 (creation) + 1 (put) + 5 (transition) + 1 (get)
        self.assertEqual(
            df[df['carrier_component'] == 'Component Source_A_1'].iloc[0]['T_end'],
            9,
        )
        # Created at 0, hence expired at 10
        self.assertEqual(df[df['mode'] == 'failing'].iloc[0]['T_end'], 10)

        # 10 (expired) + 2 (NOK_part_error_time)
        self.assertEqual(df[df['n_scrap_parts'] == 1].iloc[0]['T_end'], 12)

    def test_valid_components_wait_for_carrier(self):
        line, df = self.run_line(100, scrap_expired_components=True, assembly_condition=1000)

        # The first component is not pulled before the carrier arrives, but waits for it
        self.assertTrue(
            (df[df['T_end'].between(9, 58)]['carrier_component'] == 'Component Source_A_1').all()
        )
        df_carrier = df[df['carrier'] == 'Source_carrier_1']
        self.assertEqual(df_carrier.iloc[0]['T_end'], 59)
        self.assertEqual(df_carrier.iloc[0]['carrier_component'], 'Component Source_A_1')

        self.assertEqual(df['n_scrap_parts'].max(), 0)
        self.assertEqual(line.get_n_parts_produced(), 1)

    def test_component_expiring_at_arrival_of_carrier_is_scrapped(self):
        # The carrier arrives at T=59, the first component is created at T=0
        line, df = self.run_line(64, scrap_expired_components=True, assembly_condition=59)
        self.assertEqual(df[df['T_end'] == 61].iloc[0]['n_scrap_parts'], 1)
        self.assertNotIn('working', df['mode'].values)

        line, df = self.run_line(64, scrap_expired_components=True, assembly_condition=60)
        df_working = df[df['mode'] == 'working']
        self.assertEqual(df_working.iloc[0]['T_end'], 59)
        self.assertEqual(df_working.iloc[0]['carrier_component'], 'Component Source_A_1')
        self.assertEqual(df['n_scrap_parts'].max(), 0)

    def test_valid_components_are_assembled_like_by_default(self):
        kwargs = dict(waiting_time=0, assembly_condition=1000)
        line, _ = self.run_line(500, scrap_expired_components=True, **kwargs)
        line_default, _ = self.run_line(500, **kwargs)

        self.assertEqual(line.get_n_scrap_parts(), 0)
        self.assertEqual(line_default.get_n_scrap_parts(), 0)

        # Components are pulled while waiting for the carrier, saving the time to get them
        self.assertGreaterEqual(line.get_n_parts_produced(), line_default.get_n_parts_produced())
        self.assertLessEqual(
            line.get_n_parts_produced(),
            1.25*line_default.get_n_parts_produced(),
        )

    def test_expired_components_are_scrapped_if_output_is_blocked(self):
        # The sink is that slow that the assembly cannot push its fourth carrier until T=117
        kwargs = dict(waiting_time=0, assembly_condition=30, processing_time_sink=95)

        line_default, df_default = self.run_line(110, **kwargs)
        self.assertEqual(df_default.iloc[-1]['carrier'], 'Source_carrier_7')
        self.assertEqual(line_default.get_n_scrap_parts(), 0)
        self.assertEqual(df_default.iloc[-1]['fill'], 1)

        line, df = self.run_line(110, scrap_expired_components=True, **kwargs)
        self.assertEqual(df.iloc[-1]['carrier'], 'Source_carrier_7')
        self.assertGreater(line.get_n_scrap_parts(), 10)
        self.assertEqual(line.get_n_parts_produced(), line_default.get_n_parts_produced())

    def test_carriers_of_scrapped_components_are_returned(self):
        # Only a single component carrier exists
        line, df = self.run_line(58, scrap_expired_components=True, with_return=True)

        self.assertTrue(df['carrier'].isnull().all())
        self.assertEqual(df['carrier_component'].nunique(), 1)
        self.assertGreater(df['n_scrap_parts'].max(), 1)

    def test_carriers_of_assembled_components_are_returned_empty(self):
        for scrap_expired_components in [False, True]:
            with self.subTest(scrap_expired_components=scrap_expired_components):
                # Fails if the returned carrier still holds its part when it is filled again
                line, df = self.run_line(
                    300,
                    scrap_expired_components=scrap_expired_components,
                    with_return=True,
                    waiting_time=0,
                    assembly_condition=1000,
                )
                self.assertGreater(line.get_n_parts_produced(), 5)
                self.assertEqual(line.get_n_scrap_parts(), 0)
