declare module '*server.json?server-core' {
  const value: {
    labels: {
      catalogEdition: Record<string, string>;
      regions: Record<string, string>;
    };
  };
  export default value;
}
