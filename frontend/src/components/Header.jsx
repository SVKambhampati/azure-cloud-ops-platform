function Header({ live }) {
  return (
    <header className="header">
      <span className="logo">
        CloudOps<span className="logo-slash">/</span>Monitor
      </span>
      <span className={`mode mode--${live ? 'live' : 'demo'}`}>
        <span className="mode-dot" />
        {live ? 'Live · Azure Functions API' : 'Replay · held-out benchmark scenario'}
      </span>
      <a className="header-link" href="https://github.com/SVKambhampati/azure-cloud-ops-platform">
        Source
      </a>
    </header>
  );
}

export default Header;
