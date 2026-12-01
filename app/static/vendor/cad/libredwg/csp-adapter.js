// NAS AI Space modification: closure-based synchronous Embind adapter. GPL-3.0-or-later.
function craftInvokerFunction(humanName,argTypes,classType,cppInvokerFunc,cppTargetFunc,isAsync){
  if(argTypes.length<2)throwBindingError('Invalid argument type list');
  const method=argTypes[1]!==null&&classType!==null,stack=usesDestructorStack(argTypes);
  return createNamedFunction(humanName,function(...args){
    if(args.length!==argTypes.length-2)throwBindingError('Invalid argument count for '+humanName);
    const destructors=[],wired=[cppTargetFunc],cleanup=[];
    const convert=(type,value)=>{const result=type.toWireType(stack?destructors:null,value);if(!stack&&type.destructorFunction)cleanup.push([type.destructorFunction,result]);return result;};
    const done=()=>{if(stack)runDestructors(destructors);else for(const [destroy,value] of cleanup)destroy(value);};
    try{
      if(method)wired.push(convert(argTypes[1],this));
      for(let i=0;i<args.length;i++)wired.push(convert(argTypes[i+2],args[i]));
      const raw=cppInvokerFunc(...wired);
      return argTypes[0].name==='void'?undefined:argTypes[0].fromWireType(raw);
    }finally{done();}
  });
}
var __emval_create_invoker=function(argCount,argTypesPtr,kind){
  const [ret,...types]=emval_lookupTypes(argCount,argTypesPtr>>>0),toWire=ret.toWireType.bind(ret);
  return emval_addMethodCaller(function(handle,methodName,destructorsRef,args){
    const values=types.map((type,i)=>type.readValueFromPointer(args+i*8));
    const object=kind===3?null:Emval.toValue(handle);
    const value=kind===2?Reflect.construct(object,values):kind===1?object[getStringOrSymbol(methodName)](...values):kind===0?object(...values):values.at(-1);
    return ret.isVoid?undefined:emval_returnValue(toWire,destructorsRef,value);
  });
};
