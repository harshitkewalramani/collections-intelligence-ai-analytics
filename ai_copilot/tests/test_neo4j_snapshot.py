"""Transaction orchestration tests plus explicitly opt-in native tests. No native claims from fakes."""
import copy
import os
import networkx as nx
import pytest
from collections_ai import neo4j_io

class Result:
    def consume(self): return None

class FakeDriver:
    def __init__(self):
        self.nodes={};self.edges={};self.calls=[];self.writes=0
    def session(self,**kwargs): return self
    def __enter__(self): return self
    def __exit__(self,*args): pass
    def run(self,sql,**kwargs):
        self.calls.append(sql)
        rows=kwargs.get('rows',[])
        if 'MERGE (n:' in sql:
            for r in rows:self.nodes[r['id']]=(r['props'],kwargs['token'])
        elif 'MERGE (a)-' in sql:
            for r in rows:self.edges[(r['source'],r['target'],r['props']['rel'])]=(r['props'],kwargs['token'])
        elif 'DELETE r' in sql:self.edges={k:v for k,v in self.edges.items() if v[1]==kwargs['token']}
        elif 'DELETE n' in sql:self.nodes={k:v for k,v in self.nodes.items() if v[1]==kwargs['token']}
        return Result()
    def execute_write(self,callback):
        self.writes+=1
        old=copy.deepcopy((self.nodes,self.edges))
        try:callback(self)
        except Exception:
            self.nodes,self.edges=old
            raise

def snapshot(extra=True):
    g=nx.MultiDiGraph()
    g.add_node('Account:SYN-AUDIT-A',kind='Account',key='SYN-AUDIT-A')
    if extra:
        g.add_node('Campaign:SYN-AUDIT-C',kind='Campaign',key='SYN-AUDIT-C')
        g.add_edge('Account:SYN-AUDIT-A','Campaign:SYN-AUDIT-C',key='TARGETED_IN',rel='TARGETED_IN')
    return g

def test_repeated_import_and_replacement_orchestration():
    driver=FakeDriver()
    neo4j_io.load_graph(driver,snapshot());neo4j_io.load_graph(driver,snapshot())
    assert len(driver.nodes)==2 and len(driver.edges)==1 and driver.writes==2
    neo4j_io.load_graph(driver,snapshot(False))
    assert len(driver.nodes)==1 and not driver.edges
    assert all('CollectionsEntity' in q for q in driver.calls)
    assert not any('DETACH' in q for q in driver.calls)

def test_merge_is_explicitly_additive():
    driver=FakeDriver();neo4j_io.load_graph(driver,snapshot())
    neo4j_io.load_graph(driver,snapshot(False),replace=False)
    assert len(driver.nodes)==2 and len(driver.edges)==1

def test_invalid_snapshot_does_not_touch_driver():
    driver=FakeDriver();g=snapshot();g.nodes['Account:SYN-AUDIT-A']['kind']='invalid'
    with pytest.raises(ValueError):neo4j_io.load_graph(driver,g)
    assert not driver.calls

@pytest.mark.skipif(os.getenv('COLLECTIONS_NATIVE_NEO4J_TEST')!='1',reason='Dedicated native Neo4j test instance/credentials not enabled')
def test_native_repeat_and_snapshot_replacement():
    # This opt-in owns the CollectionsEntity namespace in the dedicated test database.
    uri=os.environ['COLLECTIONS_TEST_NEO4J_URI']
    assert ':17687' in uri, 'Use only the dedicated test server on port 17687'
    driver=neo4j_io.connect(uri,os.getenv('COLLECTIONS_TEST_NEO4J_USER','neo4j'),os.environ['COLLECTIONS_TEST_NEO4J_PASSWORD'])
    database=os.getenv('COLLECTIONS_TEST_NEO4J_DATABASE','neo4j')
    try:
        driver.verify_connectivity()
        for _ in range(2):
            neo4j_io.load_graph(driver,snapshot(),database=database)
            assert neo4j_io.consistency(driver,snapshot(),database=database)['matches']
        neo4j_io.load_graph(driver,snapshot(False),database=database)
        assert neo4j_io.consistency(driver,snapshot(False),database=database)['matches']
        with driver.session(database=database) as session:
            assert session.run('MATCH ()-[r:TARGETED_IN]->() RETURN count(r) AS n').single()['n']==0
    finally: driver.close()
